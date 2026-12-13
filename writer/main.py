"""Stream writer: consumer group `writer` on the event and fetch streams."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import signal
from dataclasses import replace
from datetime import datetime
from typing import Any

import asyncpg
from redis.exceptions import ResponseError

from shared.events import Event
from shared.heartbeat import beat, heartbeat_loop
from shared.redis_client import connect
from shared.streams import FETCH_STREAM, FetchRecord, stream_key
from writer.migrate import migrate
from writer.store import store_events, store_fetches

log = logging.getLogger("writer")

GROUP = "writer"
BATCH_MAX = 5000
BLOCK_MS = 1000
STREAMS = [
    stream_key("aircraft"),
    stream_key("earthquake"),
    stream_key("vessel"),
    stream_key("fire"),
    stream_key("storm"),
    FETCH_STREAM,
]

DEFAULT_DATABASE_URL = "postgresql://living:living@localhost:5432/living"
DEFAULT_REDIS_URL = "redis://localhost:6379/0"


def _strip_nul(v: Any) -> Any:
    """Postgres text/jsonb cannot hold NUL; remove it from every string, recursively."""
    if isinstance(v, str):
        return v.replace("\x00", "")
    if isinstance(v, dict):
        return {_strip_nul(k): _strip_nul(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_strip_nul(x) for x in v]
    return v


def _is_num(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def _parse_event(fields: dict[Any, Any]) -> Event:
    e = Event.from_fields(fields)
    if not (math.isfinite(e.lon) and math.isfinite(e.lat) and -180 <= e.lon <= 180
            and -90 <= e.lat <= 90):  # fmt: skip
        raise ValueError(f"position out of range: {e.lon}, {e.lat}")
    if not isinstance(e.attrs, dict):
        raise TypeError("attrs is not an object")
    attrs = _strip_nul(e.attrs)
    if e.kind == "earthquake":
        updated = attrs.get("updated")
        if updated is not None:
            if not isinstance(updated, str):
                raise TypeError("updated is not a string")
            if datetime.fromisoformat(updated).tzinfo is None:
                raise ValueError("updated is not timezone-aware")
        for name in ("mag", "depth_km"):
            if attrs.get(name) is not None and not _is_num(attrs[name]):
                raise TypeError(f"{name} is not a number")
        for name in ("place", "url", "magType"):
            if attrs.get(name) is not None and not isinstance(attrs[name], str):
                raise TypeError(f"{name} is not a string")
    elif e.kind == "storm":
        updated = attrs.get("updated")
        if updated is not None and (
            not isinstance(updated, str)
            or datetime.fromisoformat(updated).tzinfo is None
        ):
            raise ValueError("updated is not a timezone-aware time")
        for name in ("past", "forecast"):
            if not isinstance(attrs.get(name, []), list):
                raise TypeError(f"{name} is not a list")
        if attrs.get("wind_kmh") is not None and not _is_num(attrs["wind_kmh"]):
            raise TypeError("wind_kmh is not a number")
    elif e.kind == "fire":
        for name in ("frp", "bright_ti4"):
            if attrs.get(name) is not None and not _is_num(attrs[name]):
                raise TypeError(f"{name} is not a number")
        for name in ("confidence", "satellite", "daynight"):
            if attrs.get(name) is not None and not isinstance(attrs[name], str):
                raise TypeError(f"{name} is not a string")
    return replace(e, entity_id=_strip_nul(e.entity_id), attrs=attrs)


_DATA_ERRORS = (
    asyncpg.DataError,
    asyncpg.UntranslatableCharacterError,
    ValueError,
    TypeError,
)


def _log_dropped(what: str, entry_id: Any, key: str, exc: BaseException) -> None:
    """One line per dropped entry; the traceback only at DEBUG (a poison flood
    must not flood the logs)."""
    eid = entry_id.decode() if isinstance(entry_id, bytes) else entry_id
    log.warning(
        "dropping %s entry %s on %s: %s: %s", what, eid, key, type(exc).__name__, exc
    )
    log.debug("traceback for dropped entry %s", eid, exc_info=exc)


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
        # (stream key, entry id, parsed object or None for a dropped entry)
        items: list[tuple[str, Any, Any]] = []
        for stream, entries in resp or []:
            key = stream.decode() if isinstance(stream, bytes) else stream
            for entry_id, fields in entries:
                try:
                    if key == FETCH_STREAM:
                        obj: Any = FetchRecord.from_fields(fields)
                        obj.detail = _strip_nul(obj.detail)
                    else:
                        obj = _parse_event(fields)
                except Exception as exc:  # noqa: BLE001
                    # Poison entry: never let it stall the stream. It is acked and dropped.
                    _log_dropped("malformed", entry_id, key, exc)
                    obj = None
                items.append((key, entry_id, obj))
        if not items:
            return 0

        ack: list[tuple[str, Any]] = [(k, i) for k, i, o in items if o is None]
        live = [(k, i, o) for k, i, o in items if o is not None]
        try:
            await self._store(live)
            ack += [(k, i) for k, i, _ in live]
        except _DATA_ERRORS:
            # Something in this batch is unstorable. Isolate it entry by entry; a
            # connection or other operational error still propagates (not acked).
            log.exception("batch failed with a data error; retrying entry by entry")
            for k, i, o in live:
                try:
                    await self._store([(k, i, o)])
                except _DATA_ERRORS as exc:
                    _log_dropped("unstorable", i, k, exc)
                ack.append((k, i))

        # Ack only after the DB commit. A transient failure above leaves entries pending.
        by_key: dict[str, list[Any]] = {}
        for k, i in ack:
            by_key.setdefault(k, []).append(i)
        for k, entry_ids in by_key.items():
            await self.redis.xack(k, GROUP, *entry_ids)
        return len(items)

    async def _store(self, live: list[tuple[str, Any, Any]]) -> None:
        events = [o for _, _, o in live if isinstance(o, Event)]
        fetches = [o for _, _, o in live if isinstance(o, FetchRecord)]
        async with self.pool.acquire() as conn, conn.transaction():
            await store_events(conn, events)
            await store_fetches(conn, fetches)

    async def run(self, stop: asyncio.Event) -> None:
        needs_recovery = True
        while not stop.is_set():
            try:
                if needs_recovery:
                    # Also re-creates groups lost to a Redis restart or deleted stream.
                    await self.ensure_groups()
                    await self.recover()
                    needs_recovery = False
                await self.run_once()
                beat()  # progress proof for the container healthcheck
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


# Beat this often while migrations run (the healthcheck allows 60 s of silence).
MIGRATE_BEAT_S = 10.0


async def migrate_with_heartbeat(
    pool: Any, beat_s: float = MIGRATE_BEAT_S
) -> list[str]:
    """Run the migrations while beating the heartbeat. A migration can take
    minutes (004 builds an index over every uncompressed position); without
    beats the container healthcheck would mark the writer unhealthy and fail
    `docker compose up -d` (the API waits for a healthy writer). The beats stop
    with the migrations: from then on only stream progress counts."""
    stop = asyncio.Event()
    beats = asyncio.create_task(heartbeat_loop(stop, interval_s=beat_s))
    try:
        async with pool.acquire() as conn:
            return await migrate(conn)
    finally:
        stop.set()
        await beats


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    database_url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    redis_url = os.environ.get("REDIS_URL", DEFAULT_REDIS_URL)

    pool = await asyncpg.create_pool(database_url, min_size=1, max_size=4)
    redis = connect(redis_url)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        applied = await migrate_with_heartbeat(pool)
        if applied:
            log.info("applied migrations: %s", applied)
        log.info("writer started")
        beat()
        await Writer(redis, pool).run(stop)
    finally:
        await redis.aclose()
        await pool.close()
        log.info("writer stopped")
