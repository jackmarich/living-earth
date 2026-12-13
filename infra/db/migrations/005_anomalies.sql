-- Unusual activity found by the analytics service: one row per episode.
-- `anomalies` is kept forever and backed up (infra/backup.sh); `port_counts`
-- (vessels near each port, per detector run) is kept 30 days and pruned by analytics.
CREATE TABLE anomalies (
    id           text PRIMARY KEY,   -- '<type>:<subject>:<started_at epoch s>'
    type         text NOT NULL CHECK (type IN ('emergency','circling','dark_ship','port_congestion')),
    entity_kind  text NOT NULL CHECK (entity_kind IN ('aircraft','vessel','port')),
    entity_id    text,
    label        text NOT NULL,
    started_at   timestamptz NOT NULL,
    updated_at   timestamptz NOT NULL,
    ended_at     timestamptz,
    lon          double precision NOT NULL,
    lat          double precision NOT NULL,
    details      jsonb NOT NULL DEFAULT '{}'::jsonb
);
-- At most one active episode per (type, subject); the subject is the id's middle part.
CREATE UNIQUE INDEX anomalies_one_active ON anomalies (type, split_part(id, ':', 2)) WHERE ended_at IS NULL;
CREATE INDEX anomalies_ended_idx ON anomalies (ended_at);

CREATE TABLE port_counts (
    port  text NOT NULL,
    at    timestamptz NOT NULL,
    n     int NOT NULL,
    PRIMARY KEY (port, at)
);
