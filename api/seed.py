"""Seed live state from Postgres at startup, so a restart doesn't leave the globe empty."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg

from api.live_state import (
    AIRCRAFT_TTL_S,
    EARTHQUAKE_TTL_S,
    FIRE_TTL_S,
    STORM_TTL_S,
    VESSEL_TTL_S,
    LiveState,
)
from shared.events import Event
from shared.storms import storm_event

log = logging.getLogger("api.seed")

CONNECT_TIMEOUT_S = 5.0

_AIRCRAFT_SQL = """
SELECT DISTINCT ON (entity_id)
       entity_id, source, observed_at, received_at,
       ST_X(geom::geometry) AS lon, ST_Y(geom::geometry) AS lat,
       alt_m, speed_ms, heading_deg, attrs
FROM positions
WHERE kind = 'aircraft' AND observed_at > $1
ORDER BY entity_id, observed_at DESC
"""

_VESSEL_SQL = """
SELECT DISTINCT ON (entity_id)
       entity_id, source, observed_at, received_at,
       ST_X(geom::geometry) AS lon, ST_Y(geom::geometry) AS lat,
       speed_ms, heading_deg, attrs
FROM positions
WHERE kind = 'vessel' AND observed_at > $1
ORDER BY entity_id, observed_at DESC
"""

_QUAKE_SQL = """
SELECT id, observed_at, updated_at, received_at,
       ST_X(geom::geometry) AS lon, ST_Y(geom::geometry) AS lat,
       mag, mag_type, depth_km, place, url
FROM earthquakes
WHERE observed_at > $1
"""

# Every detection of the last 24 h, folded into cells by LiveState (same code as live).
_FIRE_SQL = """
SELECT key, observed_at, received_at,
       ST_X(geom::geometry) AS lon, ST_Y(geom::geometry) AS lat, frp
FROM fire_detections
WHERE observed_at > $1
"""

# Storms GDACS updated within the TTL and not ended.
_STORM_SQL = """
SELECT data, updated_at FROM storms
WHERE updated_at > $1 AND coalesce((data->>'ended')::boolean, false) = false
"""


def _attrs(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        raw = json.loads(raw)
    return raw if isinstance(raw, dict) else {}


def _aircraft_event(r: Any) -> Event:
    return Event(
        source=r["source"], kind="aircraft", entity_id=r["entity_id"],
        observed_at=r["observed_at"], received_at=r["received_at"], lon=r["lon"], lat=r["lat"],
        alt_m=r["alt_m"], speed_ms=r["speed_ms"], heading_deg=r["heading_deg"],
        attrs=_attrs(r["attrs"]),
    )  # fmt: skip


def _vessel_event(r: Any) -> Event:
    return Event(
        source=r["source"], kind="vessel", entity_id=r["entity_id"],
        observed_at=r["observed_at"], received_at=r["received_at"], lon=r["lon"], lat=r["lat"],
        speed_ms=r["speed_ms"], heading_deg=r["heading_deg"], attrs=_attrs(r["attrs"]),
    )  # fmt: skip


def _quake_event(r: Any) -> Event:
    attrs: dict[str, Any] = {
        "mag": r["mag"], "place": r["place"], "depth_km": r["depth_km"], "url": r["url"],
        "magType": r["mag_type"],
    }  # fmt: skip
    if r["updated_at"] is not None:
        attrs["updated"] = r["updated_at"].isoformat()
    return Event(
        source="usgs", kind="earthquake", entity_id=r["id"], observed_at=r["observed_at"],
        received_at=r["received_at"], lon=r["lon"], lat=r["lat"], attrs=attrs,
    )  # fmt: skip


def _storm_event(r: Any) -> Event:
    return storm_event(_attrs(r["data"]), r["updated_at"])


def _fire_event(r: Any) -> Event:
    return Event(
        source="firms", kind="fire", entity_id=r["key"], observed_at=r["observed_at"],
        received_at=r["received_at"], lon=r["lon"], lat=r["lat"], attrs={"frp": r["frp"]},
    )  # fmt: skip


async def seed_live_state(
    database_url: str, live: LiveState, now: datetime | None = None
) -> dict[str, int]:
    """Load the latest row per aircraft (last 15 min), vessels (30 min) and quakes
    (24 h), every fire detection of the last 24 h, and storms updated in the last
    9 h (STORM_TTL_S) that have not ended.

    Never raises: if Postgres is unreachable or a query fails, log and leave state as is.
    """
    now = now or datetime.now(UTC)
    loaded = {"aircraft": 0, "earthquake": 0, "vessel": 0, "fire": 0, "storm": 0}
    try:
        conn = await asyncpg.connect(database_url, timeout=CONNECT_TIMEOUT_S)
    except Exception:
        log.exception("seed skipped, Postgres unreachable")
        return loaded
    try:
        try:
            aircraft = await conn.fetch(
                _AIRCRAFT_SQL, now - timedelta(seconds=AIRCRAFT_TTL_S)
            )
            quakes = await conn.fetch(
                _QUAKE_SQL, now - timedelta(seconds=EARTHQUAKE_TTL_S)
            )
            vessels = await conn.fetch(
                _VESSEL_SQL, now - timedelta(seconds=VESSEL_TTL_S)
            )
        except Exception:
            log.exception("seed skipped, query failed")
            return loaded
        try:
            # On its own: on a first deploy the writer may not have made the table yet.
            fires = await conn.fetch(_FIRE_SQL, now - timedelta(seconds=FIRE_TTL_S))
        except Exception:
            log.exception("fire seed skipped, query failed")
            fires = []
        try:
            storms = await conn.fetch(_STORM_SQL, now - timedelta(seconds=STORM_TTL_S))
        except Exception:
            log.exception("storm seed skipped, query failed")
            storms = []
    finally:
        await conn.close()
    for kind, rows, build in (
        ("aircraft", aircraft, _aircraft_event),
        ("earthquake", quakes, _quake_event),
        ("vessel", vessels, _vessel_event),
        ("fire", fires, _fire_event),
        ("storm", storms, _storm_event),
    ):
        for r in rows:
            try:
                live.apply(build(r))
                loaded[kind] += 1
            except Exception:
                log.warning("seed: skipping bad %s row", kind, exc_info=True)
    log.info("seeded live state: %s", loaded)
    return loaded
