"""Emergency squawk detector: an aircraft whose newest sample in the recent window
shows 7500, 7600 or 7700, and so does every sample back to one at least 30 s
older (one sample could be a mis-decode, and overlapping adsb.fi circles can
return the same sample twice within seconds)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from analytics.config import (
    EMERGENCY_CODES,
    EMERGENCY_INTERVAL_S,
    EMERGENCY_MIN_SPACING_S,
    EMERGENCY_WINDOW_S,
)
from analytics.detector import Detector, Hit

# `s`: every sample of a flagged aircraft in the window. `anchor`: the newest sample
# at least $3 seconds older than its newest one (a repeat seconds apart is not a
# second sighting). A hit needs the newest sample and every sample back to the
# anchor to carry an emergency code; a missing squawk is not a code.
SQL = f"""
WITH flagged AS (
  SELECT DISTINCT entity_id FROM positions
  WHERE kind = 'aircraft' AND observed_at > $1::timestamptz - interval '{EMERGENCY_WINDOW_S} seconds' AND observed_at <= $1::timestamptz
    AND attrs->>'squawk' = ANY($2)),
s AS (
  SELECT p.entity_id, p.observed_at, p.attrs->>'squawk' AS sq, p.attrs->>'callsign' AS cs, p.alt_m,
         ST_X(p.geom::geometry) AS lon, ST_Y(p.geom::geometry) AS lat,
         row_number() OVER (PARTITION BY p.entity_id ORDER BY p.observed_at DESC) AS rn,
         max(p.observed_at) OVER (PARTITION BY p.entity_id) AS newest_t
  FROM positions p JOIN flagged f USING (entity_id)
  WHERE p.kind = 'aircraft' AND p.observed_at > $1::timestamptz - interval '{EMERGENCY_WINDOW_S} seconds' AND p.observed_at <= $1::timestamptz),
anchor AS (
  SELECT entity_id, max(observed_at) AS anchor_t FROM s
  WHERE observed_at <= newest_t - make_interval(secs => $3::float8)
  GROUP BY entity_id)
SELECT s.entity_id,
       a.anchor_t AS started_at,
       max(sq) FILTER (WHERE rn = 1) AS squawk,
       max(cs) FILTER (WHERE rn = 1) AS callsign,
       max(alt_m) FILTER (WHERE rn = 1) AS alt_m,
       max(lon) FILTER (WHERE rn = 1) AS lon,
       max(lat) FILTER (WHERE rn = 1) AS lat
FROM s JOIN anchor a USING (entity_id)
WHERE s.observed_at >= a.anchor_t
GROUP BY s.entity_id, a.anchor_t
HAVING bool_and(coalesce(sq = ANY($2), false))
"""


def emergency_hit(row: Any) -> Hit | None:
    """None when the newest code is missing or not an emergency code."""
    icao = row["entity_id"]
    code = row["squawk"]
    meaning = EMERGENCY_CODES.get(code)
    if meaning is None:
        return None
    callsign = (row["callsign"] or "").strip() or None
    return Hit(
        subject=icao,
        entity_kind="aircraft",
        entity_id=icao,
        label=f"{callsign or icao}: squawk {code}, {meaning}",
        started_at=row["started_at"],
        lon=row["lon"],
        lat=row["lat"],
        details={
            "squawk": code,
            "meaning": meaning,
            "callsign": callsign,
            "alt_m": row["alt_m"],
        },
    )


async def detect_emergency(conn: Any, now: datetime) -> list[Hit]:
    rows = await conn.fetch(
        SQL, now, list(EMERGENCY_CODES), float(EMERGENCY_MIN_SPACING_S)
    )
    hits = (emergency_hit(r) for r in rows)
    return [h for h in hits if h is not None]


EMERGENCY = Detector("emergency", EMERGENCY_INTERVAL_S, detect_emergency)
