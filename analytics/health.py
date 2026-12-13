"""Detector health, written to the Redis hash `health:analytics` (the same idea
as collectors' `health:<source>`)."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

HEALTH_KEY = "health:analytics"

log = logging.getLogger(__name__)


async def record(
    redis: Any,
    type: str,
    *,
    ok: bool,
    now: datetime,
    interval_s: float,
    n: int = 0,
    duration_ms: int = 0,
    error: str = "",
) -> None:
    fields = {
        f"{type}.interval_s": str(interval_s),
        f"{type}.duration_ms": str(duration_ms),
    }
    if ok:
        fields[f"{type}.last_ok_at"] = now.isoformat()
        fields[f"{type}.last_n"] = str(n)
    else:
        fields[f"{type}.last_error_at"] = now.isoformat()
        fields[f"{type}.last_error"] = error
    try:
        await redis.hset(HEALTH_KEY, mapping=fields)
    except Exception:
        log.exception("could not record %s health", type)
