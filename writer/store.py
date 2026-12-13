"""Write events and fetch records to Postgres."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from shared.events import Event
from shared.streams import FetchRecord

_POSITION_COLUMNS = [
    "kind", "source", "entity_id", "observed_at", "received_at",
    "lon", "lat", "alt_m", "speed_ms", "heading_deg", "attrs",
]  # fmt: skip

_POSITION_KINDS = ("aircraft", "vessel")

_UPSERT_QUAKE = """
INSERT INTO earthquakes
    (id, observed_at, updated_at, geom, mag, mag_type, depth_km, place, url, received_at)
VALUES ($1, $2, $3, ST_SetSRID(ST_MakePoint($4, $5), 4326)::geography,
        $6, $7, $8, $9, $10, $11)
ON CONFLICT (id) DO UPDATE SET
    observed_at = EXCLUDED.observed_at,
    updated_at  = EXCLUDED.updated_at,
    geom        = EXCLUDED.geom,
    mag         = EXCLUDED.mag,
    mag_type    = EXCLUDED.mag_type,
    depth_km    = EXCLUDED.depth_km,
    place       = EXCLUDED.place,
    url         = EXCLUDED.url,
    received_at = EXCLUDED.received_at
WHERE earthquakes.updated_at IS NULL
   OR EXCLUDED.updated_at > earthquakes.updated_at
"""


def _updated_at(e: Event) -> datetime:
    raw = e.attrs.get("updated")
    return datetime.fromisoformat(raw) if raw else e.observed_at


def _quake_row(e: Event) -> tuple[Any, ...]:
    a = e.attrs
    return (
        e.entity_id, e.observed_at, _updated_at(e), e.lon, e.lat,
        a.get("mag"), a.get("magType"), a.get("depth_km"), a.get("place"), a.get("url"),
        e.received_at,
    )  # fmt: skip


async def store_events(conn: Any, events: list[Event]) -> None:
    """Aircraft and vessels go to `positions` (bulk COPY); earthquakes are upserted."""
    aircraft = [e for e in events if e.kind in _POSITION_KINDS]
    quakes = [e for e in events if e.kind == "earthquake"]

    async with conn.transaction():
        if aircraft:
            # COPY can't write a geography value directly: stage lon/lat, then convert.
            await conn.execute(
                "CREATE TEMP TABLE _pos_stage (kind text, source text, entity_id text, "
                "observed_at timestamptz, received_at timestamptz, lon float8, lat float8, "
                "alt_m real, speed_ms real, heading_deg real, attrs jsonb) ON COMMIT DROP"
            )
            await conn.copy_records_to_table(
                "_pos_stage",
                columns=_POSITION_COLUMNS,
                records=[
                    (
                        e.kind, e.source, e.entity_id, e.observed_at, e.received_at,
                        e.lon, e.lat, e.alt_m, e.speed_ms, e.heading_deg, json.dumps(e.attrs),
                    )
                    for e in aircraft
                ],
            )  # fmt: skip
            await conn.execute(
                "INSERT INTO positions (kind, source, entity_id, observed_at, received_at, "
                "geom, alt_m, speed_ms, heading_deg, attrs) "
                "SELECT kind, source, entity_id, observed_at, received_at, "
                "ST_SetSRID(ST_MakePoint(lon, lat), 4326)::geography, "
                "alt_m, speed_ms, heading_deg, attrs FROM _pos_stage"
            )
        if quakes:
            # A batch may hold several revisions of one id; apply them oldest first.
            quakes.sort(key=_updated_at)
            await conn.executemany(_UPSERT_QUAKE, [_quake_row(e) for e in quakes])


async def store_fetches(conn: Any, records: list[FetchRecord]) -> None:
    if not records:
        return
    await conn.executemany(
        "INSERT INTO fetches (source, at, ok, cause, detail, n_events, duration_ms, lag_s) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
        [
            (
                r.source,
                r.at,
                r.ok,
                r.cause,
                r.detail,
                r.n_events,
                r.duration_ms,
                r.lag_s,
            )
            for r in records
        ],
    )
