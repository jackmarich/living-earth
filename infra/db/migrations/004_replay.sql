-- Replay (api/replay.py) reads one kind over a short time window: a 15 min
-- slice, or the last fix per entity within a kind's live TTL. The
-- (kind, entity_id, observed_at) index can only serve that by walking every
-- entity of the kind in the chunk, so its cost grows with the hours already
-- stored that day (1.9 s for aircraft at 12 h of data, measured 2026-12-13);
-- this one reads only the window.
CREATE INDEX IF NOT EXISTS positions_kind_time_idx ON positions (kind, observed_at DESC);
