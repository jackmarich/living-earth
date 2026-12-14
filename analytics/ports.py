"""Port congestion detector: ships stopped near a major port, compared with that
port's own usual count. Every run stores one count per port (so the baseline
builds itself); a port is a hit when the latest count is well above its baseline
and 72 h of history exist. While the vessel feed is down (fewer than
VESSEL_FEED_MIN_RECENT ships in the last 30 min) a run fails with VesselFeedDown:
nothing is stored and active episodes are left as they are."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from analytics.config import (
    KN_MS,
    PORT_COUNTS_KEEP_DAYS,
    PORT_INTERVAL_S,
    PORT_STOPPED_KN,
    VESSEL_FEED_MIN_RECENT,
)
from analytics.detector import Detector, Hit
from analytics.recent_vessels import create_recent_vessels, require_recent_vessels
from shared.ports import PORT_BASELINE_SQL, load_major_ports, port_status

# Ports come in as arrays. NULL speed is not stopped (the comparison is NULL, so
# the FILTER drops it); the distance test sits in the join so the GiST index is used.
COUNT_SQL = """
SELECT p.code, count(v.entity_id) FILTER (WHERE v.speed_ms < $5::float8) AS n
FROM unnest($1::text[], $2::float8[], $3::float8[], $4::float8[]) AS p(code, lon, lat, radius_m)
LEFT JOIN recent_vessels v
  ON ST_DWithin(v.geom, ST_SetSRID(ST_MakePoint(p.lon, p.lat), 4326)::geography, p.radius_m)
GROUP BY p.code
"""

INSERT_SQL = """
INSERT INTO port_counts (port, at, n)
SELECT code, $1::timestamptz, n FROM unnest($2::text[], $3::int[]) AS t(code, n)
ON CONFLICT (port, at) DO UPDATE SET n = EXCLUDED.n
"""


async def detect_ports(conn: Any, now: datetime) -> list[Hit]:
    ports = load_major_ports()
    await create_recent_vessels(conn, now)
    # The vessel feed is down or refilling: a count now would read as an empty port
    # and drag the baseline down. Raises VesselFeedDown before anything is stored.
    await require_recent_vessels(conn, VESSEL_FEED_MIN_RECENT)
    counted = await conn.fetch(
        COUNT_SQL,
        [p.code for p in ports],
        [p.lon for p in ports],
        [p.lat for p in ports],
        [p.radius_km * 1000.0 for p in ports],
        PORT_STOPPED_KN * KN_MS,
    )
    counts = {r["code"]: int(r["n"]) for r in counted}
    await conn.execute(INSERT_SQL, now, list(counts), list(counts.values()))
    await conn.execute(
        "DELETE FROM port_counts WHERE at < $1::timestamptz - make_interval(days => $2::int)",
        now,
        PORT_COUNTS_KEEP_DAYS,
    )
    stats = {r["port"]: r for r in await conn.fetch(PORT_BASELINE_SQL, now)}
    hits: list[Hit] = []
    for p in ports:
        s = stats.get(p.code)
        if s is None:
            continue
        state, _ = port_status(s["latest_n"], s["baseline"], s["first_at"], now)
        if state != "busy":
            continue
        n, baseline = s["latest_n"], s["baseline"]
        hits.append(
            Hit(
                subject=p.code,
                entity_kind="port",
                entity_id=None,
                label=f"{p.name}: {n} ships stopped (usual {round(baseline)})",
                started_at=now,
                lon=p.lon,
                lat=p.lat,
                details={
                    "port": p.code,
                    "name": p.name,
                    "n": n,
                    "baseline": baseline,
                    "radius_km": p.radius_km,
                },
            )
        )
    return hits


PORTS = Detector("port_congestion", PORT_INTERVAL_S, detect_ports)
