"""Analytics service: runs each detector on its own interval, one at a time."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import asyncpg

from analytics.circling import CIRCLING
from analytics.config import STATEMENT_TIMEOUT_S
from analytics.dark_ship import DARK_SHIP
from analytics.detector import Detector, VesselFeedDown
from analytics.emergency import EMERGENCY
from analytics.episodes import reconcile
from analytics.health import record
from analytics.ports import PORTS
from shared.events import utcnow
from shared.heartbeat import heartbeat_loop
from shared.redis_client import connect

log = logging.getLogger(__name__)

DEFAULT_DATABASE_URL = "postgresql://living:living@localhost:5432/living"
DEFAULT_REDIS_URL = "redis://localhost:6379/0"

DETECTORS: list[Detector] = [EMERGENCY, CIRCLING, DARK_SHIP, PORTS]


async def _sleep_or_stop(
    sleep: Callable[[float], Awaitable[Any]], seconds: float, stop: asyncio.Event
) -> None:
    tasks = [asyncio.ensure_future(sleep(seconds)), asyncio.ensure_future(stop.wait())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def run_detector(
    det: Detector,
    pool: Any,
    redis: Any,
    lock: asyncio.Lock,
    stop: asyncio.Event,
    *,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
    utcnow: Callable[[], datetime] = utcnow,
) -> None:
    """Run `det` forever, start to start every `interval_s` (like
    collectors.runtime.run_polling). Never raises: an error is logged, recorded,
    and the next try waits one interval. The shared lock keeps detectors from
    overlapping, so the one-connection pool never queues behind a slow query."""
    while not stop.is_set():
        started = clock()
        ok, n, error = True, 0, ""
        work_started = started
        try:
            async with lock, pool.acquire() as conn, conn.transaction():
                work_started = clock()  # not counting the wait for the lock
                await conn.execute(
                    f"SET LOCAL statement_timeout = '{int(STATEMENT_TIMEOUT_S[det.type])}s'"
                )
                await conn.execute("SET LOCAL application_name = 'analytics'")
                now = utcnow()
                hits = await det.detect(conn, now)
                await reconcile(conn, det.type, hits, now, det.interval_s)
                n = len(hits)
        except VesselFeedDown as exc:
            # Expected while Open Waters is down: a failed run, not a bug.
            ok, error = False, f"{type(exc).__name__}: {exc}"
            log.warning("%s detector skipped: %s", det.type, exc)
        except Exception as exc:
            ok, error = False, f"{type(exc).__name__}: {exc}"
            log.exception("%s detector failed", det.type)
        elapsed = clock() - started
        await record(
            redis,
            det.type,
            ok=ok,
            now=utcnow(),
            interval_s=det.interval_s,
            n=n,
            duration_ms=int((clock() - work_started) * 1000),
            error=error,
        )
        if stop.is_set():
            break
        await _sleep_or_stop(
            sleep, max(0.0, det.interval_s - elapsed) if ok else det.interval_s, stop
        )


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    database_url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    redis_url = os.environ.get("REDIS_URL", DEFAULT_REDIS_URL)

    pool = await asyncpg.create_pool(database_url, min_size=0, max_size=1)
    redis = connect(redis_url)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    lock = asyncio.Lock()
    log.info("analytics started: %s", [d.type for d in DETECTORS])
    try:
        await asyncio.gather(
            heartbeat_loop(stop),
            *(run_detector(d, pool, redis, lock, stop) for d in DETECTORS),
        )
    finally:
        await redis.aclose()
        await pool.close()
        log.info("analytics stopped")
