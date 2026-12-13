"""Shared polling loop every collector runs on."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from shared.events import Event, Source, utcnow
from shared.streams import FETCH_STREAM, FetchRecord, median_lag_s, publish

__all__ = ["Collector", "FetchRecord", "UpstreamError", "run_polling"]

log = logging.getLogger(__name__)

MAX_BACKOFF_S = 600.0
FETCH_STREAM_MAXLEN = 10_000


# A collector factory returns (source, fetch one poll, seconds between poll starts).
Collector = tuple[Source, Callable[[], Awaitable[list[Event]]], Callable[[], float]]


class UpstreamError(Exception):
    """The source's fault: HTTP >= 500, 429, timeout, connection error, bad body."""


async def _sleep_or_stop(
    sleep: Callable[[float], Awaitable[Any]], seconds: float, stop: asyncio.Event
) -> None:
    """Sleep, but return early when `stop` is set."""
    tasks = [asyncio.ensure_future(sleep(seconds)), asyncio.ensure_future(stop.wait())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def run_polling(
    *,
    source: Source,
    fetch: Callable[[], Awaitable[list[Event]]],
    interval: Callable[[], float],
    redis: Any,
    stop: asyncio.Event,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Poll `fetch` forever. On success the cadence is fixed-rate: `interval` is
    measured start to start, so request latency doesn't slow the loop down. On
    failure, back off exponentially (measured from the end of the attempt)."""
    failures = 0
    health_key = f"health:{source}"
    while not stop.is_set():
        started = clock()
        events: list[Event] = []
        cause = "ok"
        detail = ""
        try:
            events = await fetch()
            await publish(redis, events)
        except UpstreamError as exc:
            cause, detail = "upstream", str(exc) or type(exc).__name__
            log.warning("%s upstream failure: %s", source, detail)
        except Exception as exc:
            cause, detail = "internal", f"{type(exc).__name__}: {exc}"
            log.exception("%s internal failure", source)
        now = utcnow()
        ok = cause == "ok"
        record = FetchRecord(
            source=source,
            at=now,
            ok=ok,
            cause=cause,  # type: ignore[arg-type]
            detail=detail,
            n_events=len(events) if ok else 0,
            duration_ms=int((clock() - started) * 1000),
            lag_s=median_lag_s(events) if ok else None,
        )
        try:
            health = (
                {"last_ok_at": now.isoformat(), "last_n_events": str(len(events))}
                if ok
                else {"last_error_at": now.isoformat(), "last_error": detail}
            )
            await redis.xadd(
                FETCH_STREAM,
                record.to_fields(),
                maxlen=FETCH_STREAM_MAXLEN,
                approximate=True,
            )
            await redis.hset(health_key, mapping=health)
        except Exception:
            log.exception("%s could not record fetch result", source)

        if ok:
            failures = 0
            delay = max(0.0, interval() - (clock() - started))
        else:
            failures += 1
            delay = min(interval() * 2 ** min(failures, 16), MAX_BACKOFF_S)
        if stop.is_set():
            break
        await _sleep_or_stop(sleep, delay, stop)
