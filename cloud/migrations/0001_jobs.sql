CREATE TABLE IF NOT EXISTS apps (
  id TEXT PRIMARY KEY,
  key_hash TEXT UNIQUE NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
  daily_limit INTEGER NOT NULL CHECK(daily_limit BETWEEN 1 AND 10000),
  active_limit INTEGER NOT NULL CHECK(active_limit BETWEEN 1 AND 20)
);

CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  app_id TEXT NOT NULL REFERENCES apps(id),
  workflow TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  params TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN
    ('queued','submitting','running','done','failed','uncertain')),
  provider_id TEXT,
  error_code TEXT,
  output_size INTEGER,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(app_id, workflow, idempotency_key)
);
CREATE INDEX IF NOT EXISTS jobs_usage ON jobs(app_id, created_at);
CREATE INDEX IF NOT EXISTS jobs_active ON jobs(app_id, state);
CREATE INDEX IF NOT EXISTS jobs_recovery ON jobs(state, updated_at);
