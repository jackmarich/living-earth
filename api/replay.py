"""Replay of the last 24 hours: time slices of positions, and the world at one instant.

Rows use the live row format of each kind (`FIELDS`), so the browser feeds them
into the same stores as the live socket.
"""

from __future__ import annotations

import json
import math
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from api.live_state import (
    AIRCRAFT_TTL_S,
    EARTHQUAKE_TTL_S,
    FIELDS,
    FIRE_TTL_S,
    STORM_TTL_S,
    VESSEL_TTL_S,
    LiveState,
    live_row,
)
from api.seed import fire_event, quake_event
from shared.events import Event

router = APIRouter(prefix="/api/replay")

REPLAY_WINDOW_S = 24 * 3600.0  # how far back replay reaches
SLICE_MAX_S = 900.0  # longest /positions slice
REPLAY_TIMEOUT_S = 10.0  # one slice can hold ~150k aircraft rows
STATE_TIMEOUT_S = 3.0  # each state query; the answer must come in under 3 s
MOVERS = ("aircraft", "vessel", "storm")
_TTL = {"aircraft": AIRCRAFT_TTL_S, "vessel": VESSEL_TTL_S, "storm": STORM_TTL_S}

# Only the attrs each row builder reads (live_state.py), not the whole document.
_ATTRS = {
    "aircraft": "jsonb_build_object('callsign', attrs->'callsign', 'on_ground', attrs->'on_ground')",
    "vessel": "jsonb_build_object('name', attrs->'name', 'type', attrs->'type', 'flag', attrs->'flag')",
    "storm": "jsonb_build_object('name', attrs->'name', 'alert', attrs->'alert', 'wind_kmh', attrs->'wind_kmh')",
}  # fmt: skip

_COLS = """entity_id, source, observed_at, ST_X(geom::geometry) AS lon,
       ST_Y(geom::geometry) AS lat, alt_m, speed_ms, heading_deg, {attrs} AS attrs"""

# Aircraft: the newest fix per entity per 60 s bucket, then in time order.
_AIRCRAFT_SLICE_SQL = f"""
SELECT * FROM (
    SELECT DISTINCT ON (entity_id, time_bucket('60 seconds', observed_at))
           {_COLS.format(attrs=_ATTRS["aircraft"])}
    FROM positions
    WHERE kind = 'aircraft' AND observed_at >= $1 AND observed_at < $2
    ORDER BY entity_id, time_bucket('60 seconds', observed_at), observed_at DESC
) s
ORDER BY observed_at, entity_id
"""
# Vessels are stored at most once per 300 s and storms once per GDACS update: no thinning.
_SLICE_SQL = {
    kind: f"""
SELECT {_COLS.format(attrs=_ATTRS[kind])}
FROM positions
WHERE kind = '{kind}' AND observed_at >= $1 AND observed_at < $2
ORDER BY observed_at, entity_id
"""
    for kind in ("vessel", "storm")
}
_SLICE_SQL["aircraft"] = _AIRCRAFT_SLICE_SQL

# The latest fix per entity in [at - TTL, at].
_LATEST_SQL = {
    kind: f"""
SELECT DISTINCT ON (entity_id) {_COLS.format(attrs=_ATTRS[kind])}
FROM positions
WHERE kind = '{kind}' AND observed_at >= $1 AND observed_at <= $2
ORDER BY entity_id, observed_at DESC
"""
    for kind in MOVERS
}
_QUAKE_SQL = """
SELECT id, observed_at, updated_at, received_at,
       ST_X(geom::geometry) AS lon, ST_Y(geom::geometry) AS lat,
       mag, mag_type, depth_km, place, url
FROM earthquakes
WHERE observed_at >= $1 AND observed_at <= $2
"""
_FIRE_SQL = """
SELECT key, observed_at, received_at,
       ST_X(geom::geometry) AS lon, ST_Y(geom::geometry) AS lat, frp
FROM fire_detections
WHERE observed_at >= $1 AND observed_at <= $2
"""


def _position_event(kind: str, r: Any) -> Event:
    attrs = r["attrs"]
    return Event(
        source=r["source"], kind=kind, entity_id=r["entity_id"],  # type: ignore[arg-type]
        observed_at=r["observed_at"], received_at=r["observed_at"], lon=r["lon"], lat=r["lat"],
        alt_m=r["alt_m"], speed_ms=r["speed_ms"], heading_deg=r["heading_deg"],
        attrs=json.loads(attrs) if isinstance(attrs, str) else attrs or {},
    )  # fmt: skip


def _finite(name: str, t: float) -> float:
    if not math.isfinite(t):
        raise HTTPException(400, f"{name} must be epoch seconds")
    return t


def _check_recent(name: str, t: float) -> None:
    if t < time.time() - REPLAY_WINDOW_S:
        raise HTTPException(400, f"{name} is older than 24 h")


def _dt(t: float) -> datetime:
    return datetime.fromtimestamp(t, UTC)


def _json(body: dict[str, Any]) -> Response:
    """Compact JSON, without FastAPI's per-value encoder (a slice can be ~150k rows)."""
    text = json.dumps(body, separators=(",", ":"), allow_nan=False)
    return Response(text, media_type="application/json")


@router.get("/positions")
async def positions(
    request: Request,
    kind: str,
    frm: Annotated[float, Query(alias="from")],
    to: float,
) -> Response:
    """`?kind=aircraft|vessel|storm&from=<epoch>&to=<epoch>`: every stored fix in
    `[from, to)` as live rows, in time order. `to - from` ≤ 900 s, `from` within
    the last 24 h. Aircraft are thinned to the newest fix per entity per minute."""
    if kind not in MOVERS:
        raise HTTPException(400, "kind must be aircraft, vessel or storm")
    frm, to = _finite("from", frm), _finite("to", to)
    if not 0 <= to - frm <= SLICE_MAX_S:
        raise HTTPException(400, "need from <= to <= from + 900")
    _check_recent("from", frm)
    try:
        recs = await request.app.state.db.fetch(
            _SLICE_SQL[kind], _dt(frm), _dt(to), timeout=REPLAY_TIMEOUT_S
        )
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "database unavailable") from None
    rows = [live_row(_position_event(kind, r)) for r in recs]
    return _json(
        {"kind": kind, "from": frm, "to": to, "fields": FIELDS[kind], "rows": rows}
    )


@router.get("/state")
async def state(request: Request, at: float) -> Response:
    """`?at=<epoch>`: the world at one instant, as a live snapshot would have shown
    it: the latest fix per aircraft/vessel/storm within its live TTL before `at`,
    earthquakes of the 24 h before `at`, and fire cells built from the detections
    of the 24 h before `at` (the same aggregation as live)."""
    t = _finite("at", at)
    _check_recent("at", t)
    end = _dt(t)

    def since(ttl_s: float) -> datetime:
        return end - timedelta(seconds=ttl_s)

    db = request.app.state.db
    try:
        movers = {
            kind: await db.fetch(
                _LATEST_SQL[kind], since(_TTL[kind]), end, timeout=STATE_TIMEOUT_S
            )
            for kind in MOVERS
        }
        quakes = await db.fetch(
            _QUAKE_SQL, since(EARTHQUAKE_TTL_S), end, timeout=STATE_TIMEOUT_S
        )
        fires = await db.fetch(
            _FIRE_SQL, since(FIRE_TTL_S), end, timeout=STATE_TIMEOUT_S
        )
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "database unavailable") from None
    # "Seed as of `at`": the same LiveState code folds the rows (fire cells included).
    live = LiveState(clock=lambda: t)
    for kind, recs in movers.items():
        for r in recs:
            live.apply(_position_event(kind, r))
    for r in quakes:
        live.apply(quake_event(r))
    for r in fires:
        live.apply(fire_event(r))
    layers = {k: {"fields": FIELDS[k], "rows": live.rows(k)} for k in FIELDS}
    return _json({"at": t, "layers": layers})
