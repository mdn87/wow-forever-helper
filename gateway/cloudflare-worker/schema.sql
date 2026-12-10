-- WoW Forever Helper — Sponsored Tester & Prepaid Credits Gateway Schema (Cloudflare D1)
-- Privacy invariant: NEVER store regular AI prompts, screenshots, chat text, or AI replies in usage_events.
-- Only SHA-256 key hashes, budget caps, numeric token/cost metadata, and explicitly submitted
-- tester feedback reports (`feedback_submissions`, deliberately sent via POST /v1/feedback) are persisted.

CREATE TABLE IF NOT EXISTS api_keys (
    id TEXT PRIMARY KEY,
    key_hash TEXT NOT NULL UNIQUE,
    key_hint TEXT NOT NULL,
    label TEXT NOT NULL,
    budget_usd_micros INTEGER NOT NULL,
    spent_usd_micros INTEGER NOT NULL DEFAULT 0,
    reserved_usd_micros INTEGER NOT NULL DEFAULT 0,
    rpm_limit INTEGER NOT NULL DEFAULT 30,
    max_output_tokens INTEGER NOT NULL DEFAULT 2048,
    created_at INTEGER NOT NULL,
    expires_at INTEGER,
    revoked_at INTEGER,
    last_used_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_api_keys_hash ON api_keys(key_hash);

CREATE TABLE IF NOT EXISTS inflight_reservations (
    id TEXT PRIMARY KEY,
    key_id TEXT NOT NULL,
    reserved_micros INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    FOREIGN KEY (key_id) REFERENCES api_keys(id)
);

CREATE INDEX IF NOT EXISTS idx_inflight_key_exp ON inflight_reservations(key_id, expires_at);

CREATE TABLE IF NOT EXISTS usage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key_id TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    tier TEXT NOT NULL,
    protocol TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    web_searches INTEGER NOT NULL DEFAULT 0,
    est_usd_micros INTEGER NOT NULL DEFAULT 0,
    status_code INTEGER NOT NULL,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (key_id) REFERENCES api_keys(id)
);

CREATE INDEX IF NOT EXISTS idx_usage_events_key_time ON usage_events(key_id, created_at);
CREATE INDEX IF NOT EXISTS idx_usage_events_tier ON usage_events(key_id, tier);

CREATE TABLE IF NOT EXISTS feedback_submissions (
    id TEXT PRIMARY KEY,
    key_id TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    source TEXT NOT NULL DEFAULT 'dialog',
    category TEXT NOT NULL DEFAULT 'other',
    feature_area TEXT NOT NULL DEFAULT 'general',
    message TEXT NOT NULL,
    app_version TEXT NOT NULL DEFAULT '',
    ui_mode TEXT NOT NULL DEFAULT '',
    edition TEXT NOT NULL DEFAULT '',
    behavioral_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'new',
    operator_note TEXT NOT NULL DEFAULT '',
    updated_at INTEGER,
    FOREIGN KEY (key_id) REFERENCES api_keys(id)
);

CREATE INDEX IF NOT EXISTS idx_feedback_created ON feedback_submissions(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_feedback_key ON feedback_submissions(key_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback_submissions(status, created_at DESC);
