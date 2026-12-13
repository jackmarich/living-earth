"""Redis Streams helpers shared by collectors and consumers."""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from shared.events import Event, Kind, Source, _text

FETCH_STREAM = "fetches"
EVENTS_MAXLEN = 200_000  # per stream, unless STREAM_MAXLEN says otherwise
# Prod Redis has maxmemory 512 MB with noeviction. A stream only buffers events
# for the writer and the API tail, so the big kinds get shorter caps (a capped
# FIRMS poll publishes at most 20k fires, well under 50k).
STREAM_MAXLEN: dict[str, int] = {"fire": 50_000, "vessel": 100_000}
DAY_KEY_TTL_S = 3 * 86400  # today's counter, plus a little history, then gone

Cause = Literal["ok", "upstream", "internal"]


def stream_key(kind: Kind) -> str:
    return f"events:{kind}"


def stream_maxlen(kind: Kind) -> int:
    return STREAM_MAXLEN.get(kind, EVENTS_MAXLEN)


def day_key(at: datetime) -> str:
    """Counter of events published on one UTC day."""
    return f"stats:events_day:{at.astimezone(UTC):%Y-%m-%d}"


async def publish(redis: Any, events: Sequence[Event]) -> int:
    """XADD each event to its kind's stream and bump the event counters."""
    if not events:
        return 0
    by_source = Counter(e.source for e in events)
    async with redis.pipeline(transaction=False) as pipe:
        for e in events:
            pipe.xadd(
                stream_key(e.kind),
                e.to_fields(),
                maxlen=stream_maxlen(e.kind),
                approximate=True,
            )
        pipe.incrby("stats:events_total", len(events))
        for source, n in by_source.items():
            pipe.incrby(f"stats:events_total:{source}", n)
        today = day_key(datetime.now(UTC))
        pipe.incrby(today, len(events))
        pipe.expire(today, DAY_KEY_TTL_S)
        await pipe.execute()
    return len(events)


@dataclass
class FetchRecord:
    """One poll attempt of one source, for the status page."""

    source: Source
    at: datetime
    ok: bool
    cause: Cause
    detail: str
    n_events: int
    duration_ms: int
    lag_s: float | None = None

    def to_fields(self) -> dict[str, str]:
        return {
            "source": self.source,
            "at": self.at.astimezone(UTC).isoformat(),
            "ok": "1" if self.ok else "0",
            "cause": self.cause,
            "detail": self.detail,
            "n_events": str(self.n_events),
            "duration_ms": str(self.duration_ms),
            "lag_s": "" if self.lag_s is None else repr(float(self.lag_s)),
        }

    @classmethod
    def from_fields(cls, fields: dict[bytes | str, bytes | str]) -> FetchRecord:
        f = {_text(k): _text(v) for k, v in fields.items()}
        return cls(
            source=f["source"],  # type: ignore[arg-type]
            at=datetime.fromisoformat(f["at"]),
            ok=f["ok"] == "1",
            cause=f["cause"],  # type: ignore[arg-type]
            detail=f["detail"],
            n_events=int(f["n_events"]),
            duration_ms=int(f["duration_ms"]),
            lag_s=float(f["lag_s"]) if f.get("lag_s") else None,
        )


def median_lag_s(events: Sequence[Event]) -> float | None:
    if not events:
        return None
    return statistics.median(
        (e.received_at - e.observed_at).total_seconds() for e in events
    )
