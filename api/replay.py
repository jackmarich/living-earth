"""Replay of the last 24 hours: time slices of positions, and the world at one instant.

Rows use the live row format of each kind (`FIELDS`), so the browser feeds them
into the same stores as the live socket. Movers' rows come from the same
builders as live (`MOVER_ROW`), fed straight from the database records.

The API runs one event loop for every live viewer: row building and JSON run in
a worker thread, and one replay request is in flight at a time (the API
container's memory also holds the live state and the socket hub).
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from api.live_state import (
    AIRCRAFT_TTL_S,
    EARTHQUAKE_TTL_S,
    FIELDS,
    FIRE_TTL_S,
    MOVER_ROW,
    STORM_TTL_S,
    VESSEL_TTL_S,
    LiveState,
)
from api.seed import fire_event, quake_event

router = APIRouter(prefix="/api/replay")

REPLAY_WINDOW_S = 24 * 3600.0  # how far back replay reaches
SLICE_MAX_S = 900.0  # longest /positions slice
AIRCRAFT_BUCKET_S = 120  # aircraft replay: the newest fix per entity per bucket
REPLAY_TIMEOUT_S = 10.0  # one slice can hold ~75k aircraft rows
STATE_TIMEOUT_S = 3.0  # all of /state's queries together
MOVERS = ("aircraft", "vessel", "storm")
_TTL = {"aircraft": AIRCRAFT_TTL_S, "vessel": VESSEL_TTL_S, "storm": STORM_TTL_S}

# One replay request queries and builds at a time (a full aircraft slice adds
# ~80 MB to the process at its peak, measured); the others wait their turn,
# but at most SLOT_WAIT_S and at most MAX_WAITERS of them: past either limit the
# request gets 503 + Retry-After, and the browser retries.
REPLAY_CONCURRENCY = 1
SLOT_WAIT_S = 5.0
MAX_WAITERS = 8
RETRY_AFTER_S = 2


def reset_slots(app: Any) -> None:
    """A fresh replay semaphore, made at app startup inside the serving loop."""
    app.state.replay_slots = asyncio.Semaphore(REPLAY_CONCURRENCY)
    app.state.replay_waiters = 0


def _slots(request: Request) -> asyncio.Semaphore:
    state = request.app.state
    if getattr(state, "replay_slots", None) is None:  # served without a lifespan
        reset_slots(request.app)
    return state.replay_slots


def _busy() -> HTTPException:
    return HTTPException(
        503, "replay is busy", headers={"Retry-After": str(RETRY_AFTER_S)}
    )


@asynccontextmanager
async def _slot(request: Request) -> AsyncIterator[None]:
    """Hold one replay slot; 503 if MAX_WAITERS already wait or the wait passes
    SLOT_WAIT_S."""
    slots = _slots(request)
    state = request.app.state
    if slots.locked() and state.replay_waiters >= MAX_WAITERS:
        raise _busy()
    state.replay_waiters += 1
    try:
        async with asyncio.timeout(SLOT_WAIT_S):
            await slots.acquire()
    except TimeoutError:
        raise _busy() from None
    finally:
        state.replay_waiters -= 1
    try:
        yield
    finally:
        slots.release()


# Only the attrs each row builder reads (api/live_state.py), not the whole document.
ATTR_KEYS = {
    "aircraft": ("callsign", "on_ground"),
    "vessel": ("name", "type", "flag"),
    "storm": ("name", "alert", "wind_kmh"),
}


def _attrs_sql(kind: str) -> str:
    pairs = ", ".join(f"'{k}', attrs->'{k}'" for k in ATTR_KEYS[kind])
    return f"jsonb_build_object({pairs})"


# Column order is what `mover_rows` reads.
def _cols(kind: str) -> str:
    return (
        "entity_id, observed_at, ST_X(geom::geometry) AS lon, ST_Y(geom::geometry) AS lat, "
        f"alt_m, speed_ms, heading_deg, {_attrs_sql(kind)} AS attrs"
    )


_BUCKET = f"time_bucket('{AIRCRAFT_BUCKET_S} seconds', observed_at)"
_SLICE_SQL = {
    # Aircraft: the newest fix per entity per bucket, then in time order.
    "aircraft": f"""
SELECT * FROM (
    SELECT DISTINCT ON (entity_id, {_BUCKET}) {_cols("aircraft")}
    FROM positions
    WHERE kind = 'aircraft' AND observed_at >= $1 AND observed_at < $2
    ORDER BY entity_id, {_BUCKET}, observed_at DESC
) s
ORDER BY observed_at, entity_id
""",
    # Vessels are stored at most once per 300 s and storms once per GDACS update.
    **{
        kind: f"""
SELECT {_cols(kind)}
FROM positions
WHERE kind = '{kind}' AND observed_at >= $1 AND observed_at < $2
ORDER BY observed_at, entity_id
"""
        for kind in ("vessel", "storm")
    },
}

# The latest fix per entity in [at - TTL, at].
_LATEST_SQL = {
    kind: f"""
SELECT DISTINCT ON (entity_id) {_cols(kind)}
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


def mover_rows(kind: str, recs: Sequence[Sequence[Any]]) -> list[list[Any]]:
    """Live rows from records in `_cols` order (attrs as JSON text), with the
    live builders and no Event per row."""
    build = MOVER_ROW[kind]
    loads = json.loads
    return [
        build(r[0], r[2], r[3], r[4], r[5], r[6], r[1].timestamp(), loads(r[7]))
        for r in recs
    ]


def _dumps(body: dict[str, Any]) -> bytes:
    return json.dumps(body, separators=(",", ":"), allow_nan=False).encode()


def _slice_body(kind: str, frm: float, to: float, recs: list[Any]) -> bytes:
    rows = mover_rows(kind, recs)
    return _dumps(
        {"kind": kind, "from": frm, "to": to, "fields": FIELDS[kind], "rows": rows}
    )


def _state_body(
    t: float,
    kinds: Sequence[str],
    movers: dict[str, list[Any]],
    quakes: list[Any],
    fires: list[Any],
) -> bytes:
    # "Seed as of `t`": quakes and fire cells fold in a LiveState clocked at `t`.
    live = LiveState(clock=lambda: t)
    for r in quakes:
        live.apply(quake_event(r))
    for r in fires:
        live.apply(fire_event(r))
    layers = {
        k: {
            "fields": FIELDS[k],
            "rows": mover_rows(k, movers[k]) if k in movers else live.rows(k),
        }
        for k in FIELDS
        if k in kinds
    }
    return _dumps({"at": t, "layers": layers})


def _kinds(raw: str | None) -> list[str]:
    """`?kinds=a,b`: a subset of FIELDS (default all); 400 on anything else."""
    if raw is None:
        return list(FIELDS)
    kinds = raw.split(",")
    if not raw or any(k not in FIELDS for k in kinds):
        raise HTTPException(400, f"kinds must be a comma list of {', '.join(FIELDS)}")
    return [k for k in FIELDS if k in kinds]


def _finite(name: str, t: float) -> float:
    if not math.isfinite(t):
        raise HTTPException(400, f"{name} must be epoch seconds")
    return t


def _check_recent(name: str, t: float) -> None:
    if t < time.time() - REPLAY_WINDOW_S:
        raise HTTPException(400, f"{name} is older than 24 h")


def _dt(t: float) -> datetime:
    return datetime.fromtimestamp(t, UTC)


def _json(body: bytes) -> Response:
    """Compact JSON, without FastAPI's per-value encoder."""
    return Response(body, media_type="application/json")


@router.get("/positions")
async def positions(
    request: Request,
    kind: str,
    frm: Annotated[float, Query(alias="from")],
    to: float,
) -> Response:
    """`?kind=aircraft|vessel|storm&from=<epoch>&to=<epoch>`: every stored fix in
    `[from, to)` as live rows, in time order. `to - from` ≤ 900 s, `from` within
    the last 24 h. Aircraft are thinned to the newest fix per entity per 120 s."""
    if kind not in MOVERS:
        raise HTTPException(400, "kind must be aircraft, vessel or storm")
    frm, to = _finite("from", frm), _finite("to", to)
    if not 0 <= to - frm <= SLICE_MAX_S:
        raise HTTPException(400, "need from <= to <= from + 900")
    _check_recent("from", frm)
    async with _slot(request):
        try:
            recs = await request.app.state.db.fetch(
                _SLICE_SQL[kind], _dt(frm), _dt(to), timeout=REPLAY_TIMEOUT_S
            )
        except Exception:  # noqa: BLE001
            raise HTTPException(503, "database unavailable") from None
        body = await asyncio.to_thread(_slice_body, kind, frm, to, recs)
    return _json(body)


@router.get("/state")
async def state(request: Request, at: float, kinds: str | None = None) -> Response:
    """`?at=<epoch>[&kinds=a,b]`: the world at one instant, as a live snapshot
    would have shown it: the latest fix per aircraft/vessel/storm within its live
    TTL before `at`, earthquakes of the 24 h before `at`, and fire cells built
    from the detections of the 24 h before `at` (the same aggregation as live).
    `kinds` limits the layers (and the queries) to those kinds; default all."""
    t = _finite("at", at)
    _check_recent("at", t)
    want = _kinds(kinds)
    end = _dt(t)

    def since(ttl_s: float) -> datetime:
        return end - timedelta(seconds=ttl_s)

    db = request.app.state.db
    async with _slot(request):
        try:
            async with asyncio.timeout(STATE_TIMEOUT_S):  # one deadline for all
                movers = {
                    kind: await db.fetch(_LATEST_SQL[kind], since(_TTL[kind]), end)
                    for kind in MOVERS
                    if kind in want
                }
                quakes = (
                    await db.fetch(_QUAKE_SQL, since(EARTHQUAKE_TTL_S), end)
                    if "earthquake" in want
                    else []
                )
                fires = (
                    await db.fetch(_FIRE_SQL, since(FIRE_TTL_S), end)
                    if "fire" in want
                    else []
                )
        except Exception:  # noqa: BLE001  (TimeoutError included)
            raise HTTPException(503, "database unavailable") from None
        body = await asyncio.to_thread(_state_body, t, want, movers, quakes, fires)
    return _json(body)
