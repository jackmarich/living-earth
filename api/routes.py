"""REST endpoints: entity details, right-now stats, status, health."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from api.fire_cells import cell_id
from api.status import build_status

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

TRACK_WINDOW = timedelta(hours=2)
VESSEL_TRACK_WINDOW = timedelta(hours=6)
_VESSEL_ATTRS = ("type", "class", "length", "beam", "nav_status", "upstream")
HEALTH_TIMEOUT_S = 2.0
# /api/stats/now waits at most this long for the anomaly counts, then sends null.
STATS_ANOMALIES_TIMEOUT_S = 0.5
FIRE_WINDOW = timedelta(hours=24)
FIRE_DETECTIONS_MAX = 200
_CELL_RE = re.compile(r"^-?\d{1,4}:-?\d{1,4}$")

_TRACK_SQL = """
SELECT ST_X(geom::geometry) AS lon, ST_Y(geom::geometry) AS lat, observed_at
FROM positions
WHERE kind = 'aircraft' AND entity_id = $1 AND observed_at > $2
ORDER BY observed_at
"""
_VESSEL_TRACK_SQL = """
SELECT ST_X(geom::geometry) AS lon, ST_Y(geom::geometry) AS lat, observed_at, attrs
FROM positions
WHERE kind = 'vessel' AND entity_id = $1 AND observed_at > $2
ORDER BY observed_at
"""
_QUAKE_SQL = """
SELECT id, ST_X(geom::geometry) AS lon, ST_Y(geom::geometry) AS lat, mag, mag_type,
       depth_km, place, url, observed_at, updated_at
FROM earthquakes WHERE id = $1
"""

# The cell's box (a hair wider, so float edges are never missed); rows are then
# matched to the cell with the same cell_id() the live state uses.
_FIRE_SQL = """
SELECT ST_X(geom::geometry) AS lon, ST_Y(geom::geometry) AS lat, observed_at, frp,
       satellite, confidence
FROM fire_detections
WHERE observed_at > $1 AND geom && ST_MakeEnvelope($2, $3, $4, $5, 4326)::geography
ORDER BY observed_at DESC
LIMIT $6
"""
_STORM_SQL = "SELECT data FROM storms WHERE id = $1"


def _json_obj(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _epoch(dt: datetime | None) -> float | None:
    return round(dt.timestamp(), 1) if dt else None


@router.get("/entity/aircraft/{icao24}")
async def aircraft(icao24: str, request: Request) -> dict[str, Any]:
    row = request.app.state.live.get("aircraft", icao24)
    if row is None:
        raise HTTPException(404, "unknown aircraft")
    since = datetime.now(UTC) - TRACK_WINDOW
    try:
        pts = await request.app.state.db.fetch(_TRACK_SQL, icao24, since)
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "database unavailable") from None
    row["track"] = [[p["lon"], p["lat"], _epoch(p["observed_at"])] for p in pts]
    return row


@router.get("/entity/vessel/{mmsi}")
async def vessel(mmsi: str, request: Request) -> dict[str, Any]:
    row = request.app.state.live.get("vessel", mmsi)
    if row is None:
        raise HTTPException(404, "unknown vessel")
    since = datetime.now(UTC) - VESSEL_TRACK_WINDOW
    try:
        pts = await request.app.state.db.fetch(_VESSEL_TRACK_SQL, mmsi, since)
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "database unavailable") from None
    row["track"] = [[p["lon"], p["lat"], _epoch(p["observed_at"])] for p in pts]
    latest = _json_obj(pts[-1]["attrs"]) if pts else {}
    row["attrs"] = {k: latest[k] for k in _VESSEL_ATTRS if k in latest}
    return row


@router.get("/entity/earthquake/{quake_id}")
async def earthquake(quake_id: str, request: Request) -> dict[str, Any]:
    try:
        rows = await request.app.state.db.fetch(_QUAKE_SQL, quake_id)
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "database unavailable") from None
    if not rows:
        raise HTTPException(404, "unknown earthquake")
    r = rows[0]
    return {
        "id": r["id"], "lon": r["lon"], "lat": r["lat"], "mag": r["mag"],
        "mag_type": r["mag_type"], "depth_km": r["depth_km"], "place": r["place"],
        "url": r["url"], "t": _epoch(r["observed_at"]), "updated": _epoch(r["updated_at"]),
    }  # fmt: skip


def _detection(p: Any) -> list[Any]:
    frp = None if p["frp"] is None else round(p["frp"], 2)
    return [
        p["lon"], p["lat"], _epoch(p["observed_at"]), frp, p["satellite"], p["confidence"],
    ]  # fmt: skip


@router.get("/entity/fire/{cid}")
async def fire(cid: str, request: Request) -> dict[str, Any]:
    """A fire cell's live row plus its newest detections of the last 24 h:
    `[lon, lat, epoch, frp, satellite, confidence]`, newest first."""
    row = request.app.state.live.get("fire", cid) if _CELL_RE.match(cid) else None
    if row is None:
        raise HTTPException(404, "unknown fire cell")
    i, j = (int(p) for p in cid.split(":"))
    pad = 0.051
    lon0, lon1 = max(-180.0, j / 10 - pad), min(180.0, j / 10 + pad)
    lat0, lat1 = max(-90.0, i / 10 - pad), min(90.0, i / 10 + pad)
    since = datetime.now(UTC) - FIRE_WINDOW
    try:
        pts = await request.app.state.db.fetch(
            _FIRE_SQL, since, lon0, lat0, lon1, lat1, 2 * FIRE_DETECTIONS_MAX
        )
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "database unavailable") from None
    row["detections"] = [
        _detection(p) for p in pts if cell_id(p["lat"], p["lon"]) == cid
    ][:FIRE_DETECTIONS_MAX]
    return row


@router.get("/entity/storm/{storm_id}")
async def storm(storm_id: str, request: Request) -> dict[str, Any]:
    """A storm's full record: tracks, cone, metadata (see shared/storms.py).
    Live storms come from memory; a finished one from storage."""
    data = request.app.state.live.storm(storm_id)
    if data is not None:
        return data
    try:
        rows = await request.app.state.db.fetch(_STORM_SQL, storm_id)
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "database unavailable") from None
    if not rows:
        raise HTTPException(404, "unknown storm")
    return _json_obj(rows[0]["data"])


@router.get("/storms/active")
async def storms_active(request: Request) -> list[dict[str, Any]]:
    """Every live storm's full record (usually none: an empty list)."""
    return request.app.state.live.storms()


@router.get("/stats/now")
async def stats_now(request: Request) -> dict[str, Any]:
    from api.anomalies import active_counts  # anomalies imports this module

    s = request.app.state
    # Shielded: a slow build keeps going and fills the cache for the next request.
    counts = asyncio.ensure_future(active_counts(s))
    try:
        anomalies = await asyncio.wait_for(
            asyncio.shield(counts), STATS_ANOMALIES_TIMEOUT_S
        )
    except TimeoutError:
        log.debug(
            "anomaly counts took over %.1f s; sent null", STATS_ANOMALIES_TIMEOUT_S
        )
        anomalies = None
    # copy: compute() hands out its shared cached dict
    return {**s.right_now.compute(), "anomalies": anomalies}


@router.get("/status")
async def status(request: Request) -> dict[str, Any]:
    s = request.app.state
    return await s.status_cache.get(lambda: build_status(s.redis, s.db, s.started_at))


@router.get("/healthz")
async def healthz(request: Request) -> JSONResponse:
    s = request.app.state

    async def redis_ok() -> None:
        await s.redis.ping()

    async def db_ok() -> None:
        await s.db.fetch("SELECT 1", timeout=HEALTH_TIMEOUT_S)

    async def check(fn: Any) -> bool:
        try:
            await asyncio.wait_for(fn(), HEALTH_TIMEOUT_S)
            return True
        except Exception:  # noqa: BLE001
            return False

    redis, pg = await asyncio.gather(check(redis_ok), check(db_ok))
    task = s.tail_task
    tail = True if task is None else (s.health.ok and not task.done())
    checks = {"redis": redis, "postgres": pg, "stream_tail": tail}
    if all(checks.values()):
        return JSONResponse({"ok": True})
    failed = [k for k, v in checks.items() if not v]
    return JSONResponse(
        {"ok": False, "failed": failed, "checks": checks}, status_code=503
    )
