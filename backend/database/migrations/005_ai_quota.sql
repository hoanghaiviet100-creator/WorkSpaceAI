BEGIN IMMEDIATE;
ALTER TABLE accounts ADD COLUMN preferred_provider TEXT NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS ai_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    day TEXT NOT NULL,
    units INTEGER NOT NULL,
    source TEXT NOT NULL,          -- 'daily' (free allowance) or 'bonus' (granted/purchased)
    action TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    ts INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ai_usage_by_day ON ai_usage(day, source);
CREATE INDEX IF NOT EXISTS ai_usage_by_account_day ON ai_usage(account_id, day);
CREATE TABLE IF NOT EXISTS account_quota (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id),
    daily_limit INTEGER,           -- NULL = use the computed fair share
    bonus_units INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO workspace_migrations VALUES(5);
COMMIT;
