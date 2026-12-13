"""Public status: counters and feed health from Redis, error/lag aggregates from Postgres."""

from __future__ import annotations

import logging
import time
from typing import Any

from api.db import Db

log = logging.getLogger("api.status")

SOURCES = ["usgs", "adsbfi"]
COVERAGE_KEY = "health:adsbfi"

# Time-bounded: `fetches` grows ~78k rows/day, never scan it whole.
_SIZE_SQL = "SELECT pg_database_size(current_database()) AS size"
_RECENT_SQL = """
SELECT source, COALESCE(sum(n_events), 0) AS n,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY lag_s) AS median_lag
FROM fetches WHERE at > now() - interval '10 minutes' AND ok
GROUP BY source
"""
_ERRORS_SQL = """
SELECT source,
       count(*) FILTER (WHERE cause = 'upstream') AS upstream,
       count(*) FILTER (WHERE cause = 'internal') AS internal
FROM fetches WHERE at > now() - interval '24 hours' AND NOT ok
GROUP BY source
"""


def _s(v: Any) -> str | None:
    return v.decode() if isinstance(v, bytes) else v


def _hash(raw: dict[Any, Any]) -> dict[str, str]:
    return {_s(k): _s(v) for k, v in raw.items()}


def _num(v: str | None, cast: type) -> Any:
    try:
        return cast(v) if v not in (None, "") else None
    except ValueError:
        return None


async def _redis_part(redis: Any) -> dict[str, Any]:
    async with redis.pipeline(transaction=False) as pipe:
        pipe.get("stats:events_total")
        for s in SOURCES:
            pipe.get(f"stats:events_total:{s}")
        for s in SOURCES:
            pipe.hgetall(f"health:{s}")
        res = await pipe.execute()
    n = len(SOURCES)
    return {
        "total": _num(_s(res[0]), int) or 0,
        "by_source": {s: _num(_s(res[1 + i]), int) or 0 for i, s in enumerate(SOURCES)},
        "health": {s: _hash(res[1 + n + i]) for i, s in enumerate(SOURCES)},
    }


async def _db_part(db: Db) -> dict[str, Any] | None:
    """None when Postgres is down or slow."""
    try:
        size = await db.fetch(_SIZE_SQL)
        recent = await db.fetch(_RECENT_SQL)
        errors = await db.fetch(_ERRORS_SQL)
    except Exception as exc:  # noqa: BLE001
        log.warning("status: Postgres unavailable (%s)", type(exc).__name__)
        return None
    return {
        "size": int(size[0]["size"]),
        "recent": {r["source"]: r for r in recent},
        "errors": {r["source"]: r for r in errors},
    }


async def build_status(redis: Any, db: Db, started_at: float) -> dict[str, Any]:
    r = await _redis_part(redis)
    d = await _db_part(db)
    cov = r["health"]["adsbfi"]
    feeds = []
    for s in SOURCES:
        entry: dict[str, Any] = {
            "source": s,
            "last_ok_at": r["health"][s].get("last_ok_at"),
            "events_per_min": None,
            "median_lag_s": None,
            "errors_24h": None,
        }
        if d is not None:
            rec = d["recent"].get(s)
            err = d["errors"].get(s)
            entry["events_per_min"] = round(rec["n"] / 10, 2) if rec else 0.0
            entry["median_lag_s"] = (
                round(rec["median_lag"], 2)
                if rec and rec["median_lag"] is not None
                else None
            )
            entry["errors_24h"] = {
                "upstream": int(err["upstream"]) if err else 0,
                "internal": int(err["internal"]) if err else 0,
            }
        feeds.append(entry)
    return {
        "uptime_s": round(time.monotonic() - started_at),
        "events_total": r["total"],
        "events_total_by_source": r["by_source"],
        "db_size_bytes": d["size"] if d else None,
        "flight_coverage": {
            "tiles": _num(cov.get("tiles"), int),
            "fetched_last_10min": _num(cov.get("fetched_last_10min"), int),
            "median_age_s": _num(cov.get("median_age_s"), float),
        },
        "feeds": feeds,
    }
