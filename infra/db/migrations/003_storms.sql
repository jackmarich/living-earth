-- GDACS tropical cyclones: one row per storm (GDACS event id), the latest
-- record only (tracks, cone, metadata in `data`, as served by the API). A
-- storm's centre positions also go to `positions` (kind 'storm') for replay.
CREATE TABLE storms (
    id          text PRIMARY KEY,
    name        text,
    updated_at  timestamptz NOT NULL,
    data        jsonb       NOT NULL
);
CREATE INDEX storms_updated_idx ON storms (updated_at DESC);
