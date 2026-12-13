"""Stream writer: consumer group `writer` on the event and fetch streams."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import signal
from typing import Any

import asyncpg
import redis.asyncio as aioredis
from redis.exceptions import ResponseError

from shared.events import Event
from shared.streams import FETCH_STREAM, FetchRecord, stream_key
from writer.migrate import migrate
from writer.store import store_events, store_fetches

log = logging.getLogger("writer")

GROUP = "writer"
BATCH_MAX = 5000
BLOCK_MS = 1000
STREAMS = [stream_key("aircraft"), stream_key("earthquake"), FETCH_STREAM]

DEFAULT_DATABASE_URL = "postgresql://living:living@localhost:5432/living"
DEFAULT_REDIS_URL = "redis://localhost:6379/0"


def _parse_event(fields: dict[Any, Any]) -> Event:
    e = Event.from_fields(fields)
    if not (math.isfinite(e.lon) and math.isfinite(e.lat) and -180 <= e.lon <= 180
            and -90 <= e.lat <= 90):  # fmt: skip
        raise ValueError(f"position out of range: {e.lon}, {e.lat}")
    return e


class Writer:
    def __init__(self, redis: Any, pool: Any, consumer: str = "writer-1") -> None:
        self.redis = redis
        self.pool = pool
        self.consumer = consumer

    async def ensure_groups(self) -> None:
        for key in STREAMS:
            try:
                await self.redis.xgroup_create(key, GROUP, id="0", mkstream=True)
            except ResponseError as exc:
                if "BUSYGROUP" not in str(exc):
                    raise

    async def recover(self) -> int:
        """Process entries delivered to this consumer but never acked (crash recovery)."""
        total = 0
        while True:
            resp = await self.redis.xreadgroup(
                GROUP, self.consumer, {k: "0" for k in STREAMS}, count=BATCH_MAX
            )
            n = await self._handle(resp)
            if n == 0:
                return total
            total += n

    async def run_once(self, block_ms: int = BLOCK_MS) -> int:
        """Read one batch of new entries, store it, then ack. Returns entries handled."""
        resp = await self.redis.xreadgroup(
            GROUP,
            self.consumer,
            {k: ">" for k in STREAMS},
            count=BATCH_MAX,
            block=block_ms,
        )
        return await self._handle(resp)

    async def _handle(self, resp: Any) -> int:
        events: list[Event] = []
        fetches: list[FetchRecord] = []
        ids: dict[str, list[Any]] = {}
        for stream, entries in resp or []:
            key = stream.decode() if isinstance(stream, bytes) else stream
            for entry_id, fields in entries:
                ids.setdefault(key, []).append(entry_id)
                try:
                    if key == FETCH_STREAM:
                        fetches.append(FetchRecord.from_fields(fields))
                    else:
                        events.append(_parse_event(fields))
                except Exception:
                    # Poison entry: never let it stall the stream. It stays acked-and-dropped.
                    log.exception("dropping malformed entry %s on %s", entry_id, key)
        if not ids:
            return 0
        async with self.pool.acquire() as conn, conn.transaction():
            await store_events(conn, events)
            await store_fetches(conn, fetches)
        # Ack only after the DB commit. A failure above leaves entries pending.
        for key, entry_ids in ids.items():
            await self.redis.xack(key, GROUP, *entry_ids)
        return sum(len(v) for v in ids.values())

    async def run(self, stop: asyncio.Event) -> None:
        await self.ensure_groups()
        needs_recovery = True
        while not stop.is_set():
            try:
                if needs_recovery:
                    await self.recover()
                    needs_recovery = False
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                # DB or Redis hiccup: entries stay pending; re-read them after a pause.
                log.exception("writer iteration failed; retrying")
                needs_recovery = True
                try:
                    await asyncio.wait_for(stop.wait(), timeout=2.0)
                except TimeoutError:
                    pass


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    database_url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    redis_url = os.environ.get("REDIS_URL", DEFAULT_REDIS_URL)

    pool = await asyncpg.create_pool(database_url, min_size=1, max_size=4)
    redis = aioredis.from_url(redis_url)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        async with pool.acquire() as conn:
            applied = await migrate(conn)
        if applied:
            log.info("applied migrations: %s", applied)
        log.info("writer started")
        await Writer(redis, pool).run(stop)
    finally:
        await redis.aclose()
        await pool.close()
        log.info("writer stopped")
