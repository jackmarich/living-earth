"""Circling / loitering detector: an aircraft that flew a lot of path in a small
area, at altitude, with steady coverage, over the last 30 minutes. "Circling" is
path length against spread (farthest distance from the first sample), so it
catches orbits, racetracks and holding patterns but not a straight flight."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from analytics.config import (
    CIRCLING_INTERVAL_S,
    CIRCLING_MAX_GAP_S,
    CIRCLING_MIN_ALT_SAMPLES,
    CIRCLING_MIN_MEDIAN_ALT_M,
    CIRCLING_MIN_PATH_KM,
    CIRCLING_MIN_RATIO,
    CIRCLING_MIN_SAMPLES,
    CIRCLING_WINDOW_S,
)
from analytics.detector import Detector, Hit

# Stage 1 keeps aircraft with enough samples that are high enough (percentile_cont
# ignores NULL alt_m; all-NULL gives NULL, which fails the comparison, so unknown
# altitude is never "airborne"). Stage 2 only touches the candidates' rows.
# Distances are geography metres (true on the sphere, so the antimeridian and
# poles need no special case).
SQL = f"""
WITH win AS (
  SELECT entity_id, observed_at, geom, alt_m, attrs
  FROM positions
  WHERE kind = 'aircraft'
    AND observed_at > $1::timestamptz - interval '{CIRCLING_WINDOW_S} seconds'
    AND observed_at <= $1::timestamptz),
cand AS (
  SELECT entity_id, percentile_cont(0.5) WITHIN GROUP (ORDER BY alt_m) AS median_alt_m
  FROM win GROUP BY entity_id
  HAVING count(*) >= $2::int AND count(alt_m) >= $3::int
     AND percentile_cont(0.5) WITHIN GROUP (ORDER BY alt_m) >= $4::float8),
steps AS (
  SELECT w.entity_id, w.observed_at, w.geom, w.attrs, c.median_alt_m,
         extract(epoch FROM w.observed_at - lag(w.observed_at) OVER ow) AS gap_s,
         ST_Distance(w.geom, lag(w.geom) OVER ow, false) AS step_m,
         ST_Distance(w.geom, first_value(w.geom) OVER ow, false) AS spread_m
  FROM win w JOIN cand c USING (entity_id)
  WINDOW ow AS (PARTITION BY w.entity_id ORDER BY w.observed_at))
SELECT entity_id,
       min(observed_at) AS started_at,
       count(*) AS n,
       max(median_alt_m) AS median_alt_m,
       sum(step_m) AS path_m,
       max(spread_m) AS spread_m,
       (array_agg(attrs->>'callsign' ORDER BY observed_at DESC)
          FILTER (WHERE attrs->>'callsign' IS NOT NULL))[1] AS callsign,
       (array_agg(ST_X(geom::geometry) ORDER BY observed_at DESC))[1] AS lon,
       (array_agg(ST_Y(geom::geometry) ORDER BY observed_at DESC))[1] AS lat
FROM steps GROUP BY entity_id
HAVING coalesce(max(gap_s), 0) <= $5::float8
   AND sum(step_m) >= $6::float8
   AND sum(step_m) / NULLIF(max(spread_m), 0) >= $7::float8
"""


def circling_hit(row: Any) -> Hit:
    icao = row["entity_id"]
    callsign = (row["callsign"] or "").strip() or None
    return Hit(
        subject=icao,
        entity_kind="aircraft",
        entity_id=icao,
        label=f"{callsign or icao} circling",
        started_at=row["started_at"],
        lon=row["lon"],
        lat=row["lat"],
        details={
            "path_km": round(row["path_m"] / 1000, 1),
            "radius_km": round(row["spread_m"] / 1000, 1),
            "window_min": CIRCLING_WINDOW_S // 60,
            "samples": row["n"],
            "median_alt_m": round(row["median_alt_m"]),
            "callsign": callsign,
        },
    )


async def detect_circling(conn: Any, now: datetime) -> list[Hit]:
    async with conn.transaction():  # SET LOCAL needs one; nests as a savepoint
        await conn.execute("SET LOCAL work_mem = '32MB'")
        rows = await conn.fetch(
            SQL,
            now,
            CIRCLING_MIN_SAMPLES,
            CIRCLING_MIN_ALT_SAMPLES,
            CIRCLING_MIN_MEDIAN_ALT_M,
            float(CIRCLING_MAX_GAP_S),
            CIRCLING_MIN_PATH_KM * 1000,
            CIRCLING_MIN_RATIO,
        )
    return [circling_hit(r) for r in rows]


CIRCLING = Detector("circling", CIRCLING_INTERVAL_S, detect_circling)
