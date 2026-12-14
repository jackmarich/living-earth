"""Unusual-activity endpoints: anomalies and port congestion, read from the tables the
analytics service writes. The API never calls analytics; it reads `anomalies` and
`port_counts` through `Db.fetch` (3 s timeout) and the `health:analytics` hash from
Redis (2 s timeout), all behind a short cache so a flood of requests is one build."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from api.db import Db
from api.routes import _epoch, _json_obj
from api.status import REDIS_TIMEOUT_S, _hash
from shared.ports import PORT_BASELINE_SQL, load_major_ports, port_status

log = logging.getLogger("api.anomalies")

router = APIRouter(prefix="/api")

ANOMALY_LIMIT = 200
ENDED_SHOWN_H = 6  # ended episodes stay listed this long
HISTORY_WINDOW = timedelta(hours=24)
ANOMALIES_TTL_S = 10.0
FAILURE_TTL_S = 10.0  # a failed build is remembered this long (<= the shortest TTL)
PORTS_TTL_S = 60.0
STALE_FACTOR = 3  # a detector is stale after this many of its own intervals
HEALTH_KEY = "health:analytics"
DETECTORS = ("emergency", "circling", "dark_ship", "port_congestion")

_ANOMALIES_SQL = """
SELECT id, type, entity_kind, entity_id, label, started_at, updated_at, ended_at,
       lon, lat, details
FROM anomalies
WHERE ended_at IS NULL OR ended_at > $1::timestamptz - make_interval(hours => $3)
ORDER BY (ended_at IS NULL) DESC, started_at DESC
LIMIT $2
"""
_ACTIVE_SQL = (
    "SELECT type, count(*) AS n FROM anomalies WHERE ended_at IS NULL GROUP BY type"
)
_HISTORY_SQL = "SELECT at, n FROM port_counts WHERE port = $1 AND at > $2 ORDER BY at"

_UNAVAILABLE = {"error": "database unavailable"}


def _db_down() -> JSONResponse:
    return JSONResponse(_UNAVAILABLE, status_code=503)


class AnomalyCache:
    """One build per key per TTL; concurrent misses share it (StatusCache's pattern).
    A failed build is remembered for FAILURE_TTL_S, so a dead database costs one
    attempt per 10 s, not one 3 s wait per request, yet a long-TTL key (ports) does
    not stay failed for its whole TTL."""

    def __init__(self) -> None:
        self.ttls = {
            "anomalies": ANOMALIES_TTL_S,
            "active": ANOMALIES_TTL_S,
            "health": ANOMALIES_TTL_S,
            "ports": PORTS_TTL_S,
        }
        self._entries: dict[str, tuple[float, Any, BaseException | None]] = {}
        self._locks = {k: asyncio.Lock() for k in self.ttls}

    def expire(self) -> None:
        self._entries.clear()

    def _fresh(self, key: str) -> tuple[float, Any, BaseException | None] | None:
        e = self._entries.get(key)
        if e is None:
            return None
        ttl = min(self.ttls[key], FAILURE_TTL_S) if e[2] is not None else self.ttls[key]
        return e if time.monotonic() - e[0] < ttl else None

    async def get(self, key: str, build: Callable[[], Awaitable[Any]]) -> Any:
        e = self._fresh(key)
        if e is None:
            async with self._locks[key]:
                e = self._fresh(key)
                if e is None:
                    try:
                        e = (time.monotonic(), await build(), None)
                    except Exception as exc:  # noqa: BLE001
                        log.warning(
                            "%s: build failed (%s: %s)", key, type(exc).__name__, exc
                        )
                        e = (time.monotonic(), None, exc)
                    self._entries[key] = e
        if e[2] is not None:
            raise e[2]
        return e[1]


# --- builders ---------------------------------------------------------------


def _anomaly(r: Any) -> dict[str, Any]:
    return {
        "id": r["id"], "type": r["type"], "entity_kind": r["entity_kind"],
        "entity_id": r["entity_id"], "label": r["label"],
        "started_at": _epoch(r["started_at"]), "updated_at": _epoch(r["updated_at"]),
        "ended_at": _epoch(r["ended_at"]), "lon": r["lon"], "lat": r["lat"],
        "details": _json_obj(r["details"]), "ended": r["ended_at"] is not None,
    }  # fmt: skip


async def _build_active(db: Db) -> dict[str, Any]:
    rows = await db.fetch(_ACTIVE_SQL)
    by_type = {r["type"]: int(r["n"]) for r in rows}
    return {"total": sum(by_type.values()), "by_type": by_type}


def _parse_time(v: Any) -> float | None:
    try:
        dt = datetime.fromisoformat(v)
    except (TypeError, ValueError):
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).timestamp()


def judge_health(
    h: dict[str, str], now: float
) -> tuple[dict[str, bool], dict[str, float | None]]:
    """(stale_types, checked_at_types), one entry per detector. A detector is stale
    when its `last_ok_at` is missing or older than STALE_FACTOR intervals. Only
    `last_ok_at` counts: `last_error` is never cleared after a later success, so it
    says nothing about the present. Judged per type so one failing detector (dark
    ships while the vessel feed is down) doesn't pause the others."""
    stale: dict[str, bool] = {}
    checked: dict[str, float | None] = {}
    for d in DETECTORS:
        ok = _parse_time(h.get(f"{d}.last_ok_at"))
        try:
            interval = float(h[f"{d}.interval_s"])
        except (KeyError, ValueError):
            interval = None
        stale[d] = ok is None or interval is None or now - ok > STALE_FACTOR * interval
        checked[d] = None if ok is None else round(ok, 1)
    return stale, checked


async def _build_health(redis: Any) -> dict[str, Any]:
    """stale_types / checked_at_types; every value null when Redis is down or slow."""
    try:
        async with asyncio.timeout(REDIS_TIMEOUT_S):
            raw = await redis.hgetall(HEALTH_KEY)
    except Exception as exc:  # noqa: BLE001
        log.warning("anomalies: Redis unavailable (%s: %s)", type(exc).__name__, exc)
        unknown = dict.fromkeys(DETECTORS)
        return {"stale_types": unknown, "checked_at_types": dict(unknown)}
    stale, checked = judge_health(_hash(raw), time.time())
    return {"stale_types": stale, "checked_at_types": checked}


async def _build_ports(db: Db) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    counts = {r["port"]: r for r in await db.fetch(PORT_BASELINE_SQL, now)}
    out = []
    for p in load_major_ports():
        c = counts.get(p.code)
        n = c["latest_n"] if c else None
        baseline = c["baseline"] if c else None
        state, ready = port_status(n, baseline, c["first_at"] if c else None, now)
        out.append({
            "code": p.code, "name": p.name, "country": p.country, "lon": p.lon, "lat": p.lat,
            "radius_km": p.radius_km, "n": n, "at": _epoch(c["latest_at"]) if c else None,
            "baseline": None if baseline is None else round(float(baseline), 1),
            "status": state, "ready_at": _epoch(ready),
        })  # fmt: skip
    return out


def _ports_summary(ports: list[dict[str, Any]]) -> dict[str, Any]:
    learning = [p for p in ports if p["status"] == "learning"]
    ready = [p["ready_at"] for p in learning if p["ready_at"] is not None]
    return {
        "learning": len(learning),
        "total": len(ports),
        "ready_at": max(ready, default=None),
    }


async def _build_anomalies(s: Any) -> dict[str, Any]:
    rows = await s.db.fetch(
        _ANOMALIES_SQL, datetime.now(UTC), ANOMALY_LIMIT, ENDED_SHOWN_H
    )
    active = await s.anomaly_cache.get("active", lambda: _build_active(s.db))
    try:  # best effort: the list and counts must not depend on the ports summary
        summary = _ports_summary(
            await s.anomaly_cache.get("ports", lambda: _build_ports(s.db))
        )
    except Exception as exc:  # noqa: BLE001
        log.debug("request failed (%s: %s)", type(exc).__name__, exc)
        summary = None
    health = await s.anomaly_cache.get("health", lambda: _build_health(s.redis))
    return {
        "anomalies": [_anomaly(r) for r in rows],
        "active": active,
        **health,
        "ports": summary,
    }


# --- endpoints --------------------------------------------------------------


@router.get("/anomalies", response_model=None)
async def anomalies(request: Request) -> Any:
    s = request.app.state
    try:
        return await s.anomaly_cache.get("anomalies", lambda: _build_anomalies(s))
    except Exception as exc:  # noqa: BLE001
        log.debug("request failed (%s: %s)", type(exc).__name__, exc)
        return _db_down()


async def _ports_and_health(s: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ports = await s.anomaly_cache.get("ports", lambda: _build_ports(s.db))
    health = await s.anomaly_cache.get("health", lambda: _build_health(s.redis))
    return ports, health


@router.get("/ports", response_model=None)
async def ports(request: Request) -> Any:
    try:
        rows, health = await _ports_and_health(request.app.state)
    except Exception as exc:  # noqa: BLE001
        log.debug("request failed (%s: %s)", type(exc).__name__, exc)
        return _db_down()
    return {"ports": rows, "stale": health["stale_types"]["port_congestion"]}


@router.get("/ports/{code}", response_model=None)
async def port(code: str, request: Request) -> Any:
    s = request.app.state
    if code not in {p.code for p in load_major_ports()}:
        return JSONResponse({"error": "unknown port"}, status_code=404)
    try:
        rows, health = await _ports_and_health(s)
        hist = await s.db.fetch(_HISTORY_SQL, code, datetime.now(UTC) - HISTORY_WINDOW)
    except Exception as exc:  # noqa: BLE001
        log.debug("request failed (%s: %s)", type(exc).__name__, exc)
        return _db_down()
    row = next(p for p in rows if p["code"] == code)
    return {
        **row,
        "history": [[_epoch(h["at"]), h["n"]] for h in hist],
        "stale": health["stale_types"]["port_congestion"],
    }


async def active_counts(s: Any) -> dict[str, Any] | None:
    """For /api/stats/now: None when the database part failed."""
    try:
        a = await s.anomaly_cache.get("active", lambda: _build_active(s.db))
    except Exception as exc:  # noqa: BLE001
        log.debug("request failed (%s: %s)", type(exc).__name__, exc)
        return None
    return {"active": a["total"], "by_type": a["by_type"]}
