"""Emergency squawk detector: an aircraft whose last two samples in the recent
window both show 7500, 7600 or 7700 (one sample could be a mis-decode)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from analytics.config import EMERGENCY_CODES, EMERGENCY_INTERVAL_S, EMERGENCY_WINDOW_S
from analytics.detector import Detector, Hit

SQL = f"""
WITH flagged AS (
  SELECT DISTINCT entity_id FROM positions
  WHERE kind = 'aircraft' AND observed_at > $1::timestamptz - interval '{EMERGENCY_WINDOW_S} seconds' AND observed_at <= $1::timestamptz
    AND attrs->>'squawk' = ANY($2)),
last2 AS (
  SELECT p.entity_id, p.observed_at, p.attrs->>'squawk' AS sq, p.attrs->>'callsign' AS cs, p.alt_m,
         ST_X(p.geom::geometry) AS lon, ST_Y(p.geom::geometry) AS lat,
         row_number() OVER (PARTITION BY p.entity_id ORDER BY p.observed_at DESC) AS rn
  FROM positions p JOIN flagged f USING (entity_id)
  WHERE p.kind = 'aircraft' AND p.observed_at > $1::timestamptz - interval '{EMERGENCY_WINDOW_S} seconds' AND p.observed_at <= $1::timestamptz)
SELECT entity_id,
       min(observed_at) AS started_at,
       max(sq) FILTER (WHERE rn = 1) AS squawk,
       max(cs) FILTER (WHERE rn = 1) AS callsign,
       max(alt_m) FILTER (WHERE rn = 1) AS alt_m,
       max(lon) FILTER (WHERE rn = 1) AS lon,
       max(lat) FILTER (WHERE rn = 1) AS lat
FROM last2 WHERE rn <= 2 GROUP BY entity_id
HAVING count(*) = 2 AND count(*) FILTER (WHERE sq = ANY($2)) = 2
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
    rows = await conn.fetch(SQL, now, list(EMERGENCY_CODES))
    hits = (emergency_hit(r) for r in rows)
    return [h for h in hits if h is not None]


EMERGENCY = Detector("emergency", EMERGENCY_INTERVAL_S, detect_emergency)
