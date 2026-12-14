"""Dark ship detector: a vessel that was under way, then stopped reporting for
2-12 h while other vessels around it kept reporting, and not near a major port.
Quiet cases are the usual innocent ones: a ship moored or anchored (slow
history), a ship that reached port, and a coverage hole (no neighbours). A gap in
our own vessel feed is ruled out by the feed guard: unless every 30-minute slice
of the last 2 h saw at least VESSEL_FEED_MIN_RECENT ships, the run fails with
VesselFeedDown (no hits, and active episodes are not ended)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from analytics.config import (
    DARK_HISTORY_S,
    DARK_INTERVAL_S,
    DARK_MAX_SILENCE_S,
    DARK_MIN_MEDIAN_KN,
    DARK_MIN_NEIGHBOURS,
    DARK_MIN_REPORTS,
    DARK_MIN_SILENCE_S,
    DARK_NEIGHBOUR_KM,
    DARK_PORT_CLEARANCE_KM,
    KN_MS,
    VESSEL_FEED_MIN_RECENT,
    VESSEL_FEED_SLICE_S,
)
from analytics.detector import Detector, Hit, VesselFeedDown
from analytics.recent_vessels import create_recent_vessels, require_recent_vessels
from shared.ports import load_major_ports

# Stage 1 `last`: each vessel's last report in the silence range (served by
# positions_kind_time_idx). Stage 2 `hist`: its 3 h before that, by the
# (kind, entity_id, observed_at) index; percentile_cont ignores NULL speeds and
# gives NULL for all-NULL, which fails the comparison (unknown is not "moving").
# Stage 3: nearest major port, geography metres. Stage 4: neighbours from the
# temp table (each other vessel's latest report in the last 30 min), GiST-indexed.
SQL = """
WITH last AS (
  SELECT entity_id, max(observed_at) AS last_t
  FROM positions
  WHERE kind = 'vessel'
    AND observed_at > $1::timestamptz - make_interval(secs => $2::float8)
    AND observed_at <= $1::timestamptz
  GROUP BY entity_id
  HAVING max(observed_at) <= $1::timestamptz - make_interval(secs => $3::float8)),
hist AS (
  SELECT l.entity_id, l.last_t, h.n, h.median_ms, h.last_geom, h.name
  FROM last l
  CROSS JOIN LATERAL (
    SELECT count(*) AS n,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY p.speed_ms) AS median_ms,
           (array_agg(p.geom ORDER BY p.observed_at DESC))[1] AS last_geom,
           (array_agg(p.attrs->>'name' ORDER BY p.observed_at DESC)
              FILTER (WHERE p.attrs->>'name' IS NOT NULL))[1] AS name
    FROM positions p
    WHERE p.kind = 'vessel' AND p.entity_id = l.entity_id
      AND p.observed_at >= l.last_t - make_interval(secs => $4::float8)
      AND p.observed_at <= l.last_t) h
  WHERE h.n >= $5::int AND h.median_ms >= $6::float8),
ports AS (
  SELECT ST_SetSRID(ST_MakePoint(lon, lat), 4326)::geography AS geom
  FROM unnest($7::float8[], $8::float8[]) AS p(lon, lat)),
clear AS (
  SELECT h.*, (SELECT min(ST_Distance(h.last_geom, p.geom, false)) FROM ports p) AS nearest_port_m
  FROM hist h)
SELECT c.entity_id, c.last_t, c.n, c.median_ms, c.name, c.nearest_port_m, nb.neighbours,
       ST_X(c.last_geom::geometry) AS lon, ST_Y(c.last_geom::geometry) AS lat
FROM clear c
CROSS JOIN LATERAL (
  SELECT count(*) AS neighbours
  FROM recent_vessels r
  WHERE r.entity_id <> c.entity_id AND ST_DWithin(r.geom, c.last_geom, $10::float8)) nb
WHERE c.nearest_port_m > $9::float8 AND nb.neighbours >= $11::int
ORDER BY c.entity_id
"""


# Ships seen in each VESSEL_FEED_SLICE_S slice of the last DARK_MIN_SILENCE_S, oldest
# slices only: slice 0 (the newest) is the recent_vessels window, already checked.
# A range read on positions_kind_time_idx, run only after that cheap check passed.
FEED_SQL = """
SELECT floor(extract(epoch FROM $1::timestamptz - observed_at) / $3::float8)::int AS slice,
       count(DISTINCT entity_id) AS n
FROM positions
WHERE kind = 'vessel'
  AND observed_at > $1::timestamptz - make_interval(secs => $2::float8)
  AND observed_at <= $1::timestamptz - make_interval(secs => $3::float8)
GROUP BY 1
"""


async def require_feed_healthy(conn: Any, now: datetime) -> None:
    """Raise VesselFeedDown unless the vessel feed reached the floor now and in every
    slice of the minimum silence, so a ship silent that long was silent while the
    feed was working. A floor of 0 turns the guard off."""
    await require_recent_vessels(conn, VESSEL_FEED_MIN_RECENT)
    if VESSEL_FEED_MIN_RECENT <= 0:
        return
    rows = await conn.fetch(
        FEED_SQL, now, float(DARK_MIN_SILENCE_S), float(VESSEL_FEED_SLICE_S)
    )
    seen = {r["slice"]: r["n"] for r in rows}
    step = int(VESSEL_FEED_SLICE_S // 60)
    for i in range(1, int(DARK_MIN_SILENCE_S // VESSEL_FEED_SLICE_S)):
        n = seen.get(i, 0)
        if n < VESSEL_FEED_MIN_RECENT:
            raise VesselFeedDown(
                f"vessel feed {i * step}-{(i + 1) * step} min ago: "
                f"{n} ships < {VESSEL_FEED_MIN_RECENT}"
            )


def dark_ship_hit(row: Any) -> Hit:
    mmsi = row["entity_id"]
    name = (row["name"] or "").strip() or None
    return Hit(
        subject=mmsi,
        entity_kind="vessel",
        entity_id=mmsi,
        label=f"{name or 'MMSI ' + mmsi} stopped transmitting",
        started_at=row["last_t"],
        lon=row["lon"],
        lat=row["lat"],
        details={
            "last_report_at": row["last_t"].isoformat(),
            "reports_3h": row["n"],
            "median_speed_kn": round(row["median_ms"] / KN_MS, 1),
            "neighbours": row["neighbours"],
            "nearest_port_km": round(row["nearest_port_m"] / 1000, 1),
            "name": name,
        },
    )


async def detect_dark_ships(conn: Any, now: datetime) -> list[Hit]:
    ports = load_major_ports()
    async with conn.transaction():  # the temp table lives for one transaction
        await create_recent_vessels(conn, now)
        await require_feed_healthy(conn, now)
        rows = await conn.fetch(
            SQL,
            now,
            float(DARK_MAX_SILENCE_S),
            float(DARK_MIN_SILENCE_S),
            float(DARK_HISTORY_S),
            DARK_MIN_REPORTS,
            DARK_MIN_MEDIAN_KN * KN_MS,
            [p.lon for p in ports],
            [p.lat for p in ports],
            DARK_PORT_CLEARANCE_KM * 1000.0,
            DARK_NEIGHBOUR_KM * 1000.0,
            DARK_MIN_NEIGHBOURS,
        )
    return [dark_ship_hit(r) for r in rows]


DARK_SHIP = Detector("dark_ship", DARK_INTERVAL_S, detect_dark_ships)
