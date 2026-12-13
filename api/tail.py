"""Tail the event streams with plain XREAD (no consumer group: every API instance sees all)."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from api.live_state import LiveState
from shared.events import Event
from shared.streams import stream_key

log = logging.getLogger("api.tail")

STREAMS = [
    stream_key("aircraft"),
    stream_key("earthquake"),
    stream_key("vessel"),
    stream_key("fire"),
    stream_key("storm"),
]
BLOCK_MS = 1000
BATCH = 1000
BACKOFF_START_S = 1.0
BACKOFF_MAX_S = 30.0


@dataclass
class TailHealth:
    ok: bool = False
    restarts: int = 0
    applied: int = 0
    skipped: int = 0
    last_error: str | None = None


async def note_stream_ids(redis: Any) -> dict[str, str]:
    """Current last id of each stream ("0-0" if empty), to start tailing from."""
    ids: dict[str, str] = {}
    for key in STREAMS:
        last = await redis.xrevrange(key, count=1)
        if last:
            raw = last[0][0]
            ids[key] = raw.decode() if isinstance(raw, bytes) else raw
        else:
            ids[key] = "0-0"
    return ids


async def tail(
    redis: Any,
    live: LiveState,
    health: TailHealth,
    ids: dict[str, str] | None = None,
    backoff_start: float = BACKOFF_START_S,
    block_ms: int = BLOCK_MS,
) -> None:
    """Run forever. Bad entries are skipped; any other failure is retried with backoff."""
    backoff = backoff_start
    while True:
        try:
            if ids is None:
                ids = await note_stream_ids(redis)
            resp = await redis.xread(ids, count=BATCH, block=block_ms)
            health.ok = True
            backoff = backoff_start
            for key, entries in resp or []:
                skey = key.decode() if isinstance(key, bytes) else key
                for entry_id, fields in entries:
                    ids[skey] = (
                        entry_id.decode() if isinstance(entry_id, bytes) else entry_id
                    )
                    try:
                        live.apply(Event.from_fields(fields))
                        health.applied += 1
                    except Exception:
                        health.skipped += 1
                        log.warning(
                            "skipping malformed entry %s in %s",
                            entry_id,
                            skey,
                            exc_info=True,
                        )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            health.ok = False
            health.restarts += 1
            health.last_error = repr(exc)
            log.exception("tail failed, retrying in %.0fs", backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX_S)
