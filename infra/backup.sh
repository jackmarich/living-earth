#!/usr/bin/env bash
# Nightly backup of the tables worth keeping (earthquakes, storms, anomalies, fetches).
# Positions (a 7-day rolling window) and fire_detections (30 days) are not
# backed up. Keeps 14 days of dumps.
#
# Env overrides: BACKUP_DIR (default <repo>/backups), RETENTION_DAYS (14),
# COMPOSE_PROJECT (default living-earth).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKUP_DIR="${BACKUP_DIR:-$REPO/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
PROJECT="${COMPOSE_PROJECT:-living-earth}"
COMPOSE=(docker compose -p "$PROJECT" --env-file "$REPO/.env" -f "$REPO/infra/docker-compose.prod.yml")

mkdir -p "$BACKUP_DIR"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
out="$BACKUP_DIR/living-$stamp.dump"

# fetches is a TimescaleDB hypertable: `pg_dump --table=fetches` would dump only
# the empty parent, silently losing every row (chunks live elsewhere). So:
#   earthquakes, storms, anomalies -> custom-format pg_dump (plain tables: schema +
#                          data, pg_restore); storms is the only record of past
#                          storms, anomalies the only record of past detections
#   fetches     -> gzipped CSV via COPY (reload with \copy into the migrated table)
# Each is written to a temp name first so a failed run leaves no truncated file.
"${COMPOSE[@]}" exec -T db pg_dump -U living -d living -Fc \
  --table=earthquakes --table=storms --table=anomalies > "$out.partial"
mv "$out.partial" "$out"

fout="$BACKUP_DIR/fetches-$stamp.csv.gz"
"${COMPOSE[@]}" exec -T db psql -U living -d living -qc \
  "\\copy (SELECT * FROM fetches ORDER BY at) TO STDOUT WITH CSV HEADER" \
  | gzip > "$fout.partial"
mv "$fout.partial" "$fout"

find "$BACKUP_DIR" \( -name 'living-*.dump' -o -name 'fetches-*.csv.gz' \) \
  -mtime +"$RETENTION_DAYS" -delete
echo "backup written: $out ($(wc -c < "$out") bytes), $fout ($(wc -c < "$fout") bytes)"
