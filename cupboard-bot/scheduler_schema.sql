CREATE TABLE IF NOT EXISTS operations (
    key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    due REAL NOT NULL,
    user_ids TEXT NOT NULL,
    occasion TEXT NOT NULL,
    age INTEGER NOT NULL,
    expires REAL,
    ready_at REAL NOT NULL,
    step INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    messages TEXT,
    change_time REAL,
    failure_reason TEXT,
    completed INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS ready_operations
    ON operations (ready_at, due, key)
    WHERE completed = 0;

CREATE TABLE IF NOT EXISTS scheduler (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    planned_until REAL,
    rate_limited_until REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS chat_limits (
    chat_id TEXT PRIMARY KEY,
    available_at REAL NOT NULL
);

INSERT OR IGNORE INTO scheduler (id) VALUES (1);
