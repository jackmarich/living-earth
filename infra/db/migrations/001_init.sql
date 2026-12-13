CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);

-- Moving things (aircraft now; vessels etc. later). Short-lived history.
CREATE TABLE positions (
    kind         text        NOT NULL,
    source       text        NOT NULL,
    entity_id    text        NOT NULL,
    observed_at  timestamptz NOT NULL,
    received_at  timestamptz NOT NULL,
    geom         geography(Point, 4326) NOT NULL,
    alt_m        real,
    speed_ms     real,
    heading_deg  real,
    attrs        jsonb       NOT NULL DEFAULT '{}'::jsonb
);
SELECT create_hypertable('positions', 'observed_at', chunk_time_interval => INTERVAL '1 day');
CREATE INDEX positions_entity_idx ON positions (kind, entity_id, observed_at DESC);
ALTER TABLE positions SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'kind, entity_id',
    timescaledb.compress_orderby = 'observed_at DESC'
);
SELECT add_compression_policy('positions', INTERVAL '1 day');
SELECT add_retention_policy('positions', INTERVAL '7 days');

-- Earthquakes are kept forever, one row per USGS event id, updated in place.
CREATE TABLE earthquakes (
    id           text PRIMARY KEY,
    observed_at  timestamptz NOT NULL,
    updated_at   timestamptz,
    geom         geography(Point, 4326) NOT NULL,
    mag          real,
    mag_type     text,
    depth_km     real,
    place        text,
    url          text,
    received_at  timestamptz NOT NULL
);
CREATE INDEX earthquakes_observed_idx ON earthquakes (observed_at DESC);
CREATE INDEX earthquakes_geom_idx ON earthquakes USING gist (geom);

-- One row per collector poll; feeds the status page and gap reports.
CREATE TABLE fetches (
    source       text        NOT NULL,
    at           timestamptz NOT NULL,
    ok           boolean     NOT NULL,
    cause        text        NOT NULL,
    detail       text        NOT NULL DEFAULT '',
    n_events     int         NOT NULL,
    duration_ms  int         NOT NULL,
    lag_s        real
);
SELECT create_hypertable('fetches', 'at');
CREATE INDEX fetches_source_idx ON fetches (source, at DESC);
SELECT add_retention_policy('fetches', INTERVAL '30 days');
