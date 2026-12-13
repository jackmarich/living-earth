"""Open Waters AIS: ship positions from anonymous vector tiles.

`GET /v1/vessels/tiles/{z}/{x}/{y}` answers a Mapbox Vector Tile (layer `vessels`)
with every vessel in the tile. Limit: 600 tile requests/min per address; we start
at most 2 a second.

Thinning. In crowded areas the server keeps one vessel per 64x64-unit cell of the
4096 extent ("one vessel in each few pixels"), so a thinned tile comes back with
*fewer* features than an unthinned one; a count threshold alone never sees it
(measured 2026-12-13: tile 4/8/5 returned 930 features, its four children 3,942).
A tile splits into its four children when it reports >= 1,900 features (about to
hit the 2,000 thinning point) or when it carries the thinning signature: at least
200 features and no 64-unit cell holding two of them. We ask the server for fresh
vessels only (`kind=vessel&max_age=1800`), which keeps tiles small and unthinned
far more often.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

import httpx

from collectors.adsbfi import Spacing
from collectors.mvt import decode_points
from collectors.runtime import Collector, UpstreamError
from shared.events import Event, utcnow

log = logging.getLogger(__name__)

TILE_URL = "https://ais.openwaters.io/v1/vessels/tiles/{z}/{x}/{y}"
# Server-side filters: the same vessels parse_tile keeps, so the server thins less.
TILE_PARAMS = {"kind": "vessel", "max_age": "1800"}
USER_AGENT = "living-earth/2 (+https://earth.jackmarich.com)"
LAYER = "vessels"
TIMEOUT_S = 20.0
REQUEST_SPACING_S = 0.5  # at most 2 request starts a second (limit: 600/min)

KT_TO_MS = 0.514444
MAX_AGE_S = 1800
MAX_MMSI = 999_999_999

BASE_Z = 4
MAX_Z = 7
SPLIT_AT = 1900  # raw features in the response
MERGE_BELOW = 400  # children's summed counts
THIN_CELLS = 64  # thinned tiles hold at most one feature per extent/64 cell
THIN_MIN = 200  # fewer features than this can't be told apart from a sparse tile

# Steady-state target below the 2 req/s start rate, leaving room for failures.
BUDGET_RPS = 1.8
_RECENT_S = 600.0
_PICKS_KEPT = 100

TileKey = tuple[int, int, int]


# --- tiles -> events ------------------------------------------------------------


def tile_to_lonlat(
    z: int, x: int, y: int, px: float, py: float, extent: int
) -> tuple[float, float]:
    """Web Mercator tile coordinates (py grows downward) -> (lon, lat) in degrees."""
    n = 2**z
    fx = (x + px / extent) / n
    fy = (y + py / extent) / n
    lon = fx * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * fy))))
    return lon, lat


def _num(v: Any) -> float | None:
    """A finite number, or None. Booleans and strings don't count."""
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        return None
    return v


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _angle(v: Any) -> float | None:
    n = _num(v)
    return n if n is not None and 0 <= n < 360 else None


def _inside(px: int, py: int, extent: int) -> bool:
    """Features in the tile buffer belong to the neighbouring tile, which reports them too."""
    return 0 <= px < extent and 0 <= py < extent


_ATTRS = (("name", "name", str), ("type", "type", int), ("class", "class", str), ("flag", "flag", str),
          ("length", "length", (int, float)), ("beam", "beam", (int, float)),
          ("nav_status", "nav_status", int), ("upstream", "source", str))  # fmt: skip


def _event(
    px: int, py: int, p: dict[str, Any], tile: TileKey, extent: int, now: datetime
) -> Event | None:
    if p.get("kind") != "vessel" or not _inside(px, py, extent):
        return None
    mmsi = _int(p.get("mmsi"))
    age = _num(p.get("age_s"))
    if mmsi is None or not 0 < mmsi <= MAX_MMSI or age is None or age > MAX_AGE_S:
        return None
    lon, lat = tile_to_lonlat(*tile, px, py, extent)
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        return None
    sog = _num(p.get("sog"))
    heading = _angle(p.get("heading"))
    if heading is None:
        heading = _angle(p.get("cog"))
    attrs = {
        key: p[field]
        for key, field, typ in _ATTRS
        if isinstance(p.get(field), typ) and not isinstance(p.get(field), bool)
    }
    return Event(
        source="openwaters",
        kind="vessel",
        entity_id=str(mmsi),
        observed_at=now - timedelta(seconds=max(0.0, age)),
        received_at=now,
        lon=lon,
        lat=lat,
        speed_ms=None if sog is None else sog * KT_TO_MS,
        heading_deg=heading,
        attrs=attrs,
    )


def _events(
    points: list[tuple[int, int, dict[str, Any]]],
    extent: int,
    tile: TileKey,
    now: datetime,
) -> list[Event]:
    out = []
    for px, py, props in points:
        e = _event(px, py, props, tile, extent, now)
        if e is not None:
            out.append(e)
    return out


def parse_tile(data: bytes, z: int, x: int, y: int, now: datetime) -> list[Event]:
    """One vector tile -> vessel events. Drops base stations, AtoNs and other
    non-vessels, reports older than 30 min, bad MMSIs and buffer features.
    Raises ValueError on a malformed tile."""
    extent, points = decode_points(data, LAYER)
    return _events(points, extent, (z, x, y), now)


def looks_thinned(points: Iterable[tuple[int, int, Any]], extent: int) -> bool:
    """True if the tile carries the server's thinning signature: many features,
    none sharing an extent/64 cell. Real unthinned traffic clusters (ports,
    lanes), so hundreds of features spread exactly one per cell means thinning."""
    cell = max(1, extent // THIN_CELLS)
    seen: set[tuple[int, int]] = set()
    for px, py, _ in points:
        if not _inside(px, py, extent):
            continue
        c = (px // cell, py // cell)
        if c in seen:
            return False
        seen.add(c)
    return len(seen) >= THIN_MIN


# --- scheduling ---------------------------------------------------------------------


def due_interval_s(count: int) -> float:
    """How often a tile should be refreshed, given how many vessels it held."""
    if count >= 200:
        return 120.0
    if count >= 1:
        return 300.0
    return 1800.0


def tile_id(key: TileKey) -> str:
    return "{}/{}/{}".format(*key)


def _children(key: TileKey) -> list[TileKey]:
    z, x, y = key
    return [(z + 1, 2 * x + i, 2 * y + j) for j in (0, 1) for i in (0, 1)]


def _parent(key: TileKey) -> TileKey:
    z, x, y = key
    return (z - 1, x // 2, y // 2)


@dataclass
class _State:
    fetched_at: datetime
    count: int
    thinned: bool = False
    fetched: bool = True  # False: a placeholder (never fetched, or just split/merged)


class VesselTileScheduler:
    """Quadtree of Web Mercator tiles, z4 (256 tiles) down to z7; always fetch
    the most overdue leaf. Thinned or near-full tiles split into children;
    children whose summed counts drop below 400 merge back."""

    def __init__(self, start: datetime | None = None) -> None:
        start = start or utcnow()
        # A never-fetched tile looks like an empty tile one interval old: due at once,
        # but a known-busy tile restored from Redis outranks it.
        self._unknown_at = start - timedelta(seconds=due_interval_s(0))
        n = 2**BASE_Z
        self._leaves: dict[TileKey, _State] = {
            (BASE_Z, x, y): _State(self._unknown_at, 0, fetched=False)
            for x in range(n)
            for y in range(n)
        }
        self._picked: deque[float] = deque(maxlen=_PICKS_KEPT)
        self._dirty: set[TileKey] = set()
        self._removed: set[TileKey] = set()

    def tiles(self) -> list[TileKey]:
        return sorted(self._leaves)

    def _score(self, key: TileKey, now: datetime) -> float:
        st = self._leaves[key]
        return (now - st.fetched_at).total_seconds() / due_interval_s(st.count)

    def _best(self, now: datetime) -> tuple[TileKey, float]:
        key = min(self._leaves, key=lambda k: (-self._score(k, now), k))
        return key, self._score(key, now)

    def next_score(self, now: datetime) -> float:
        return self._best(now)[1]

    def next_tile(self, now: datetime) -> TileKey:
        key, score = self._best(now)
        self._picked.append(score)
        return key

    def seconds_until_due(self, now: datetime) -> float:
        due = min(
            st.fetched_at + timedelta(seconds=due_interval_s(st.count))
            for st in self._leaves.values()
        )
        return max(0.0, (due - now).total_seconds())

    # -- state changes --

    def _set(self, key: TileKey, st: _State) -> None:
        self._leaves[key] = st
        self._dirty.add(key)
        self._removed.discard(key)

    def _drop(self, key: TileKey) -> None:
        del self._leaves[key]
        self._dirty.discard(key)
        self._removed.add(key)

    def _split(self, key: TileKey, now: datetime, count: int) -> None:
        self._drop(key)
        # Children are overdue at once (twice their interval, a quarter of the
        # parent's load), so they go ahead of never-fetched base tiles.
        share = count // 4
        due_now = now - timedelta(seconds=2 * due_interval_s(share))
        for kid in _children(key):
            self._set(kid, _State(due_now, share, fetched=False))

    def _maybe_merge(self, key: TileKey, now: datetime) -> None:
        if key[0] <= BASE_Z:
            return
        parent = _parent(key)
        kids = [self._leaves.get(k) for k in _children(parent)]
        if any(st is None or not st.fetched or st.thinned for st in kids):
            return
        total = sum(st.count for st in kids if st is not None)
        if total >= MERGE_BELOW:
            return
        oldest = min(st.fetched_at for st in kids if st is not None)
        for k in _children(parent):
            self._drop(k)
        self._set(parent, _State(oldest, total))

    def record(self, key: TileKey, now: datetime, count: int, *, raw_count: int | None = None,
               thinned: bool = False) -> None:  # fmt: skip
        """A successful fetch: `count` vessels inside the tile, `raw_count` features
        in the response (default: count), `thinned` if it carried the signature."""
        if key not in self._leaves:
            return  # split or merged away while the request was in flight
        raw = count if raw_count is None else raw_count
        if key[0] < MAX_Z and (raw >= SPLIT_AT or thinned):
            self._split(key, now, count)
            return
        self._set(key, _State(now, count, thinned))
        self._maybe_merge(key, now)

    def record_failure(self, key: TileKey, now: datetime) -> None:
        """Count a failed attempt as a visit so one bad tile can't hog the budget."""
        st = self._leaves.get(key)
        if st is not None:
            self._set(key, _State(now, st.count, st.thinned, st.fetched))

    def restore(
        self, tid: str, fetched_at: datetime, count: int, thinned: bool = False
    ) -> bool:
        """Load saved state for one leaf, splitting its ancestors as needed.
        Restore in ascending zoom. False if the id is not a valid tile."""
        try:
            z, x, y = (int(p) for p in tid.split("/"))
        except ValueError:
            return False
        if not BASE_Z <= z <= MAX_Z or not (0 <= x < 2**z and 0 <= y < 2**z):
            return False
        key = (z, x, y)
        path = [key]
        while path[-1][0] > BASE_Z:
            path.append(_parent(path[-1]))
        for anc in reversed(path[1:]):
            if anc in self._leaves:
                st = self._leaves.pop(anc)
                for kid in _children(anc):
                    self._leaves[kid] = _State(
                        st.fetched_at, st.count // 4, fetched=False
                    )
        if key not in self._leaves:
            return False  # already split deeper by a finer restored tile
        self._leaves[key] = _State(fetched_at, count, thinned)
        return True

    def drain_changes(self) -> tuple[dict[str, str], list[str]]:
        """Leaves changed since the last call ("epoch,count,thinned") and ids removed."""
        saved = {
            tile_id(
                k
            ): f"{self._leaves[k].fetched_at.timestamp():.0f},{self._leaves[k].count},"
            f"{int(self._leaves[k].thinned)}"
            for k in sorted(self._dirty)
        }
        removed = sorted(tile_id(k) for k in self._removed)
        self._dirty.clear()
        self._removed.clear()
        return saved, removed

    def coverage(self, now: datetime) -> dict[str, float | int | None]:
        ages = [
            (now - st.fetched_at).total_seconds()
            for st in self._leaves.values()
            if st.fetched
        ]
        out: dict[str, float | int | None] = {
            "tiles": len(self._leaves),
            "fetched_last_10min": sum(1 for a in ages if a <= _RECENT_S),
            "median_age_s": float(median(ages)) if ages else 0.0,
            "demand_rps": round(
                sum(1.0 / due_interval_s(st.count) for st in self._leaves.values()), 4
            ),
            "budget_rps": BUDGET_RPS,
            "stretch": round(median(self._picked), 3) if self._picked else None,
            # Leaves at max zoom still thinned: ships we cannot see.
            "thinned_at_max_z": sum(
                1 for k, st in self._leaves.items() if k[0] == MAX_Z and st.thinned
            ),
        }
        for z in range(BASE_Z, MAX_Z + 1):
            out[f"tiles_z{z}"] = sum(1 for k in self._leaves if k[0] == z)
        return out


# --- de-duplication ----------------------------------------------------------------------

EMIT_EVERY = timedelta(seconds=300)


class ShipThrottle:
    """Per MMSI: never emit an observation older than one already emitted (so
    overlapping tiles can't make a ship jump back), and re-emit only once the
    observation is >= 300 s newer than the last one emitted."""

    MAX_AGE = timedelta(hours=1)
    PRUNE_EVERY = timedelta(minutes=5)

    def __init__(self, clock: Callable[[], datetime] = utcnow) -> None:
        self._clock = clock
        self._last: dict[str, datetime] = {}
        self._last_prune = clock()

    def size(self) -> int:
        return len(self._last)

    def admit(self, events: Iterable[Event]) -> list[Event]:
        self._prune()
        newest: dict[str, Event] = {}
        for e in events:
            cur = newest.get(e.entity_id)
            if cur is None or e.observed_at > cur.observed_at:
                newest[e.entity_id] = e
        out = []
        for mmsi, e in newest.items():
            last = self._last.get(mmsi)
            if last is None or e.observed_at - last >= EMIT_EVERY:
                self._last[mmsi] = e.observed_at
                out.append(e)
        return out

    def _prune(self) -> None:
        now = self._clock()
        if now - self._last_prune < self.PRUNE_EVERY:
            return
        self._last_prune = now
        cutoff = now - self.MAX_AGE
        self._last = {k: v for k, v in self._last.items() if v >= cutoff}


# --- fetching ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class TileResult:
    events: list[Event]
    count: int  # features inside the tile
    raw_count: int  # features in the response, buffer included
    thinned: bool


async def fetch_tile(client: httpx.AsyncClient, key: TileKey) -> TileResult:
    z, x, y = key
    try:
        resp = await client.get(
            TILE_URL.format(z=z, x=x, y=y), params=TILE_PARAMS, timeout=TIMEOUT_S,
            headers={"User-Agent": USER_AGENT},
        )  # fmt: skip
        resp.raise_for_status()
        now = utcnow()
        extent, points = decode_points(resp.content, LAYER)
        return TileResult(
            events=_events(points, extent, key, now),
            count=sum(1 for px, py, _ in points if _inside(px, py, extent)),
            raw_count=len(points),
            thinned=looks_thinned(points, extent),
        )
    except httpx.HTTPStatusError as exc:
        raise UpstreamError(f"Open Waters HTTP {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise UpstreamError(
            f"Open Waters request failed: {type(exc).__name__}"
        ) from exc
    except (ValueError, OverflowError) as exc:
        raise UpstreamError(f"Open Waters bad tile: {type(exc).__name__}") from exc


TILE_STATE_KEY = "tiles:openwaters"
HEALTH_KEY = "health:openwaters"


def _text(v: bytes | str) -> str:
    return v.decode() if isinstance(v, bytes) else v


async def _restore(scheduler: VesselTileScheduler, redis: Any) -> None:
    """Load per-tile state saved by a previous run (best effort)."""
    try:
        saved = await redis.hgetall(TILE_STATE_KEY)
    except Exception:
        log.exception("openwaters could not restore tile state")
        return
    rows = []
    for raw_id, raw_val in saved.items():
        try:
            tid, parts = _text(raw_id), _text(raw_val).split(",")
            z = int(tid.split("/")[0])
            epoch, count = float(parts[0]), int(parts[1])
            thinned = len(parts) > 2 and parts[2] == "1"
            rows.append((z, tid, datetime.fromtimestamp(epoch, UTC), count, thinned))
        except (ValueError, IndexError, OverflowError, OSError, AttributeError):
            continue  # skip a corrupt entry
    for _, tid, at, count, thinned in sorted(rows, key=lambda r: r[0]):
        scheduler.restore(tid, at, count, thinned)


async def _save(scheduler: VesselTileScheduler, redis: Any, now: datetime) -> None:
    try:
        saved, removed = scheduler.drain_changes()
        if removed:
            await redis.hdel(TILE_STATE_KEY, *removed)
        if saved:
            await redis.hset(TILE_STATE_KEY, mapping=saved)
        cov = scheduler.coverage(now)
        await redis.hset(
            HEALTH_KEY, mapping={k: str(v) for k, v in cov.items() if v is not None}
        )
    except Exception:
        log.exception("openwaters could not write tile state")


def make_collector(
    client: httpx.AsyncClient,
    redis: Any,
    *,
    scheduler: VesselTileScheduler | None = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Collector:
    """One poll = one tile, the most overdue. Tile state goes to `tiles:openwaters`
    so a restart resumes the split tree; coverage to `health:openwaters`. The
    interval waits for the next due tile, never less than the request spacing."""
    sched = scheduler or VesselTileScheduler()
    throttle = ShipThrottle()
    spacing = Spacing(REQUEST_SPACING_S, sleep, clock)
    restored = False

    async def fetch() -> list[Event]:
        nonlocal restored
        if not restored:
            restored = True
            await _restore(sched, redis)
        key = sched.next_tile(utcnow())
        await spacing.wait()  # the 2 req/s cap, by request start
        try:
            result = await fetch_tile(client, key)
        except UpstreamError:
            sched.record_failure(key, utcnow())
            raise
        now = utcnow()
        sched.record(
            key, now, result.count, raw_count=result.raw_count, thinned=result.thinned
        )
        await _save(sched, redis, now)
        return throttle.admit(result.events)

    def interval() -> float:
        return max(REQUEST_SPACING_S, sched.seconds_until_due(utcnow()))

    return "openwaters", fetch, interval
