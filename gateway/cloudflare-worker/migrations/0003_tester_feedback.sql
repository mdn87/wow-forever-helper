-- Migration 0003: Explicit tester feedback submissions (`POST /v1/feedback`, `GET /admin/feedback`).
-- Apply once to an existing wow-companion-gateway D1 database before deploying the updated Worker.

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
