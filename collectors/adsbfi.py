"""adsb.fi open data: aircraft within 250 NM of a tile centre."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from collectors.runtime import UpstreamError
from collectors.tiles import RADIUS_NM, Tile, TileScheduler, make_tiles
from shared.events import Event, utcnow

log = logging.getLogger(__name__)

ADSBFI_URL = "https://opendata.adsb.fi/api/v3/lat/{lat:.4f}/lon/{lon:.4f}/dist/{dist}"
REQUEST_SPACING_S = 1.1  # the endpoint allows 1 request/second
TIMEOUT_S = 20.0
USER_AGENT = "living-earth/0.1 (portfolio project)"

FT_TO_M = 0.3048
KT_TO_MS = 0.514444


def _num(v: Any) -> float | None:
    """A finite number, or None. Booleans and strings don't count."""
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        return None
    return float(v)


def _scaled(v: Any, factor: float) -> float | None:
    n = _num(v)
    return None if n is None else n * factor


def parse_adsbfi(doc: dict[str, Any], received_at: datetime) -> list[Event]:
    """Aircraft list -> events. `now` is epoch milliseconds, altitudes feet, gs knots."""
    now_ms = _num(doc.get("now"))
    response_time = datetime.fromtimestamp(now_ms / 1000, UTC) if now_ms is not None else received_at
    events: list[Event] = []
    for ac in doc["ac"]:
        hex_ = ac.get("hex")
        lat, lon = _num(ac.get("lat")), _num(ac.get("lon"))
        if not isinstance(hex_, str) or not hex_:
            continue  # one bad aircraft must not cost the whole tile
        if lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 180:
            continue
        seen_pos = _num(ac.get("seen_pos"))
        observed_at = response_time - timedelta(seconds=seen_pos) if seen_pos is not None else response_time

        on_ground = ac.get("alt_baro") == "ground"
        alt_m = _scaled(ac.get("alt_geom"), FT_TO_M)
        if alt_m is None:
            alt_m = _scaled(ac.get("alt_baro"), FT_TO_M)
        if alt_m is None and on_ground:
            alt_m = 0.0

        attrs: dict[str, Any] = {"on_ground": on_ground}
        callsign = ac.get("flight")
        if isinstance(callsign, str) and callsign.strip():
            attrs["callsign"] = callsign.strip()
        for key, field in (("squawk", "squawk"), ("category", "category"), ("registration", "r"), ("type", "t")):
            if ac.get(field) is not None:
                attrs[key] = ac[field]

        events.append(
            Event(
                source="adsbfi",
                kind="aircraft",
                entity_id=hex_.lower(),
                observed_at=observed_at,
                received_at=received_at,
                lon=lon,
                lat=lat,
                alt_m=alt_m,
                speed_ms=_scaled(ac.get("gs"), KT_TO_MS),
                heading_deg=_num(ac.get("track")),
                attrs=attrs,
            )
        )
    return events


class LatestSeen:
    """Drops events we've already seen, e.g. from overlapping tiles."""

    MAX_AGE = timedelta(hours=1)
    PRUNE_EVERY = timedelta(minutes=5)

    def __init__(self, clock: Callable[[], datetime] = utcnow) -> None:
        self._clock = clock
        self._newest: dict[str, datetime] = {}
        self._last_prune = clock()

    def is_newer(self, e: Event) -> bool:
        self._prune()
        prev = self._newest.get(e.entity_id)
        if prev is not None and e.observed_at <= prev:
            return False
        self._newest[e.entity_id] = e.observed_at
        return True

    def _prune(self) -> None:
        now = self._clock()
        if now - self._last_prune < self.PRUNE_EVERY:
            return
        self._last_prune = now
        cutoff = now - self.MAX_AGE
        self._newest = {k: v for k, v in self._newest.items() if v >= cutoff}


async def fetch_tile(client: httpx.AsyncClient, tile: Tile) -> list[Event]:
    url = ADSBFI_URL.format(lat=tile.lat, lon=tile.lon, dist=RADIUS_NM)
    try:
        resp = await client.get(url, timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
        return parse_adsbfi(resp.json(), utcnow())
    except httpx.HTTPStatusError as exc:
        raise UpstreamError(f"adsb.fi HTTP {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise UpstreamError(f"adsb.fi request failed: {type(exc).__name__}") from exc
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise UpstreamError(f"adsb.fi bad response: {type(exc).__name__}") from exc


TILE_STATE_KEY = "tiles:adsbfi"
HEALTH_KEY = "health:adsbfi"


async def _restore_scheduler(scheduler: TileScheduler, redis: Any) -> None:
    """Load per-tile state saved by a previous run (best effort)."""
    try:
        saved = await redis.hgetall(TILE_STATE_KEY)
    except Exception:
        log.exception("adsbfi could not restore tile state")
        return
    for raw_id, raw_val in saved.items():
        try:
            tile_id = raw_id.decode() if isinstance(raw_id, bytes) else raw_id
            val = raw_val.decode() if isinstance(raw_val, bytes) else raw_val
            epoch, count = val.split(",")
            scheduler.restore(tile_id, datetime.fromtimestamp(float(epoch), UTC), int(count))
        except (ValueError, OverflowError, OSError, AttributeError):
            continue  # skip a corrupt entry


class Spacing:
    """Guarantees request *starts* are at least `spacing` seconds apart."""

    def __init__(
        self,
        spacing: float,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.spacing = spacing
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None

    async def wait(self) -> None:
        if self._last is not None:
            wait = self._last + self.spacing - self._clock()
            if wait > 0:
                await self._sleep(wait)
        self._last = self._clock()


def make_fetch(
    client: httpx.AsyncClient,
    redis: Any,
    *,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Callable[[], Awaitable[list[Event]]]:
    """One poll = one tile: the most overdue one. Coverage goes to `health:adsbfi`,
    per-tile state to `tiles:adsbfi` so a restart doesn't begin a blind sweep."""
    scheduler = TileScheduler(make_tiles())
    seen = LatestSeen()
    spacing = Spacing(REQUEST_SPACING_S, sleep, clock)
    restored = False

    async def fetch() -> list[Event]:
        nonlocal restored
        if not restored:
            restored = True
            await _restore_scheduler(scheduler, redis)
        tile = scheduler.next_tile(utcnow())
        await spacing.wait()  # the hard 1 req/1.1 s limit, by request start
        try:
            events = await fetch_tile(client, tile)
        except UpstreamError:
            scheduler.record_failure(tile.id, utcnow())
            raise
        now = utcnow()
        scheduler.record(tile.id, now, len(events))
        try:
            await redis.hset(TILE_STATE_KEY, tile.id, f"{now.timestamp():.0f},{len(events)}")
            cov = scheduler.coverage(now)
            await redis.hset(HEALTH_KEY, mapping={k: str(v) for k, v in cov.items() if v is not None})
        except Exception:
            log.exception("adsbfi could not write tile state")
        return [e for e in events if seen.is_newer(e)]

    return fetch
