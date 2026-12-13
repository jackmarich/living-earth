-- Replay (api/replay.py) reads one kind over a short time window: a 15 min
-- slice, or the last fix per entity within a kind's live TTL. The
-- (kind, entity_id, observed_at) index can only serve that by walking every
-- entity of the kind in the chunk, so its cost grows with the hours already
-- stored that day. Vessels and storms read this one, which covers only the
-- window. Aircraft are left out: they are most of the inserts, and their
-- replay queries are served by positions_observed_at_idx (the default
-- hypertable index) just as well (plans measured 2026-12-13).
CREATE INDEX IF NOT EXISTS positions_kind_time_idx ON positions (kind, observed_at DESC)
    WHERE kind <> 'aircraft';
