-- Migration 0002: Atomic concurrent spending-cap and RPM reservation tracking (PR #51 P1).
-- Apply once to an existing wow-companion-gateway D1 database before deploying the updated Worker.

ALTER TABLE api_keys ADD COLUMN reserved_usd_micros INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS inflight_reservations (
    id TEXT PRIMARY KEY,
    key_id TEXT NOT NULL,
    reserved_micros INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    FOREIGN KEY (key_id) REFERENCES api_keys(id)
);

CREATE INDEX IF NOT EXISTS idx_inflight_key_exp ON inflight_reservations(key_id, expires_at);
