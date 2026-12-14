"""Latest report of every vessel seen in the last 30 minutes, as a temp table
shared by the port and dark-ship detectors (one range read of `positions`)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from analytics.config import PORT_RECENT_S
from analytics.detector import VesselFeedDown


async def create_recent_vessels(conn: Any, now: datetime) -> None:
    """Must run inside a transaction (the table is dropped on commit)."""
    await conn.execute(
        """
        CREATE TEMP TABLE recent_vessels ON COMMIT DROP AS
        SELECT DISTINCT ON (entity_id) entity_id, geom, speed_ms, observed_at
        FROM positions
        WHERE kind = 'vessel'
          AND observed_at > $1::timestamptz - make_interval(secs => $2::int)
          AND observed_at <= $1::timestamptz
        ORDER BY entity_id, observed_at DESC
        """,
        now,
        PORT_RECENT_S,
    )
    await conn.execute("CREATE INDEX ON recent_vessels USING gist (geom)")
    await conn.execute("ANALYZE recent_vessels")


async def recent_vessel_count(conn: Any) -> int:
    """Ships in the temp table: how healthy the vessel feed is right now."""
    return int(await conn.fetchval("SELECT count(*) FROM recent_vessels"))


async def require_recent_vessels(conn: Any, floor: int) -> None:
    """Raise VesselFeedDown when fewer than `floor` ships reported in the last 30 min."""
    n = await recent_vessel_count(conn)
    if n < floor:
        raise VesselFeedDown(f"recent_vessels has {n} rows < {floor}")
