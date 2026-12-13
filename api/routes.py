"""REST endpoints: entity details, right-now stats, status, health."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from api.status import build_status

router = APIRouter(prefix="/api")

TRACK_WINDOW = timedelta(hours=2)
VESSEL_TRACK_WINDOW = timedelta(hours=6)
_VESSEL_ATTRS = ("type", "class", "length", "beam", "nav_status", "upstream")
HEALTH_TIMEOUT_S = 2.0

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


@router.get("/stats/now")
async def stats_now(request: Request) -> dict[str, Any]:
    return request.app.state.right_now.compute()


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
