-- NASA FIRMS fire detections (VIIRS 375 m), one row per detection. The
-- collector emits each detection once; the unique (key, observed_at) index
-- makes a re-delivered one a no-op (INSERT ... ON CONFLICT DO NOTHING).
CREATE TABLE fire_detections (
    observed_at  timestamptz NOT NULL,
    received_at  timestamptz NOT NULL,
    geom         geography(Point, 4326) NOT NULL,
    frp          real,
    bright_ti4   real,
    confidence   text,
    satellite    text,
    daynight     text,
    key          text        NOT NULL
);
SELECT create_hypertable('fire_detections', 'observed_at',
                         chunk_time_interval => INTERVAL '1 day',
                         create_default_indexes => false);
CREATE UNIQUE INDEX fire_detections_key_idx ON fire_detections (key, observed_at);
CREATE INDEX fire_detections_observed_idx ON fire_detections (observed_at DESC);
CREATE INDEX fire_detections_geom_idx ON fire_detections USING gist (geom);
-- The "24 h" files actually span ~42 h of acquisitions (measured 2026-12-13),
-- so a detection arrives at most ~42 h after it was made: chunks older than
-- 2 days are final and can be compressed.
ALTER TABLE fire_detections SET (
    timescaledb.compress,
    timescaledb.compress_orderby = 'observed_at DESC'
);
SELECT add_compression_policy('fire_detections', INTERVAL '2 days');
SELECT add_retention_policy('fire_detections', INTERVAL '30 days');
