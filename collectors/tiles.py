"""Tile the globe into 250 NM circles and decide which one to fetch next.

adsb.fi's public endpoint only answers radius queries (max 250 NM) at one
request per second, so we cover the world with a hexagonal-style grid of
circles and spend each request on the tile most overdue for a refresh. Busy
airspace is due often; empty ocean is due rarely.

Budget: requests start at most once per 1.1 s (0.91 req/s). The due intervals
are tiered so the steady-state demand, sum(1 / interval) over all tiles, stays
under BUDGET_RPS for a realistic mix; see test_steady_state_demand_fits_the_request_budget.
When demand exceeds what we can fetch, every interval stretches by the same
factor; `stretch` in the coverage report measures it.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

from shared.events import utcnow

RADIUS_NM = 250
RADIUS_KM = 463.0
EARTH_RADIUS_KM = 6371.0

# Spacing shrink factors (1.0 would be the ideal flat-plane hex lattice).
COLUMN_SLACK = 0.80
ROW_SLACK = 0.92
_KM_PER_DEG_LAT = math.pi * EARTH_RADIUS_KM / 180
_RECENT_S = 600.0


@dataclass(frozen=True)
class Tile:
    id: str
    lat: float
    lon: float


def make_tiles(lat_min: float = -60.0, lat_max: float = 75.0) -> list[Tile]:
    """Hex-style grid: rows ~1.5 R apart, centres ~sqrt(3) R apart within a row.

    Alternate rows are shifted by half a spacing. The per-row column count is
    rounded up so the spacing never exceeds sqrt(3) R, which keeps full
    coverage while the parallels shrink towards the poles.
    """
    row_step = ROW_SLACK * 1.5 * RADIUS_KM / _KM_PER_DEG_LAT
    # Rows have different column counts, so neighbouring rows drift out of
    # hex alignment; the slack factors tighten both spacings so the worst gap
    # between tiles stays inside one radius (see test_tiles_cover_sample).
    col_km = COLUMN_SLACK * math.sqrt(3) * RADIUS_KM
    tiles: list[Tile] = []
    r = 0
    while True:
        lat = lat_min + r * row_step
        if lat > 90.0:
            break
        circumference_km = 2 * math.pi * EARTH_RADIUS_KM * math.cos(math.radians(lat))
        cols = max(1, math.ceil(circumference_km / col_km))
        spacing = 360.0 / cols
        offset = 0.5 * spacing if r % 2 else 0.0
        for c in range(cols):
            lon = -180.0 + offset + c * spacing
            tiles.append(Tile(id=f"r{r:02d}c{c:02d}", lat=round(lat, 4), lon=round(lon, 4)))
        if lat >= lat_max:
            break
        r += 1
    return tiles


def due_interval_s(count: int) -> float:
    """How often a tile should be refreshed, given how many aircraft it held.

    Sparse tiles (1-9 aircraft) stay well inside the 900 s aircraft expiry, so
    lone oceanic flights don't blink out; empty tiles are checked hourly.
    """
    if count >= 50:
        return 150.0
    if count >= 10:
        return 300.0
    if count >= 1:
        return 450.0
    return 3600.0


# Target steady-state request rate: below the 1 / 1.1 s = 0.91 req/s cadence,
# leaving headroom for failures and slow responses.
BUDGET_RPS = 0.85
_PICKS_KEPT = 100


def demand_rps(counts: Iterable[int]) -> float:
    """Requests per second needed to refresh every tile on its due interval."""
    return sum(1.0 / due_interval_s(c) for c in counts)


# A never-fetched tile is treated as last fetched this long before startup, with
# no aircraft: it is due at once, like an empty tile one interval old, so tiles
# known to be busy (restored from Redis) outrank it and refreshes interleave
# with the sweep.
UNKNOWN_AGE_S = due_interval_s(0)
# On a first-ever start, tiles nearest this latitude (busy northern mid-latitudes)
# go first among equals.
PRIORITY_LAT = 40.0


class TileScheduler:
    """In-memory scheduler: always fetch the most overdue tile next."""

    def __init__(self, tiles: list[Tile], start: datetime | None = None) -> None:
        self._tiles = sorted(tiles, key=lambda t: t.id)
        self._by_id = {t.id: t for t in self._tiles}
        self._unknown_at = (start or utcnow()) - timedelta(seconds=UNKNOWN_AGE_S)
        self._fetched_at: dict[str, datetime] = {}
        self._counts: dict[str, int] = {}
        # Overdue factor (age / due interval) of recently picked tiles.
        self._picked: deque[float] = deque(maxlen=_PICKS_KEPT)

    def _score(self, tile: Tile, now: datetime) -> float:
        fetched = self._fetched_at.get(tile.id, self._unknown_at)
        count = self._counts.get(tile.id, 0)
        return (now - fetched).total_seconds() / due_interval_s(count)

    def _best(self, now: datetime) -> tuple[Tile, float]:
        def key(tile: Tile) -> tuple[float, float, str]:
            return (-self._score(tile, now), abs(tile.lat - PRIORITY_LAT), tile.id)

        tile = min(self._tiles, key=key)
        return tile, self._score(tile, now)

    def next_score(self, now: datetime) -> float:
        return self._best(now)[1]

    def next_tile(self, now: datetime) -> Tile:
        tile, score = self._best(now)
        self._picked.append(score)
        return tile

    def restore(self, tile_id: str, fetched_at: datetime, count: int) -> bool:
        """Load saved state for one tile; False if the tile is not in this grid."""
        if tile_id not in self._by_id:
            return False
        self.record(tile_id, fetched_at, count)
        return True

    def record(self, tile_id: str, now: datetime, count: int) -> None:
        self._fetched_at[tile_id] = now
        self._counts[tile_id] = count

    def record_failure(self, tile_id: str, now: datetime) -> None:
        """Count a failed attempt as a visit so one bad tile can't hog the budget."""
        self.record(tile_id, now, self._counts.get(tile_id, 0))

    def coverage(self, now: datetime) -> dict[str, float | int | None]:
        """Coverage plus load. `stretch` is the median overdue factor of recent
        picks: <= 1 means tiles are fetched on time, 2 means every interval is
        running twice as long as planned (demand above what we can fetch)."""
        ages = [(now - t).total_seconds() for t in self._fetched_at.values()]
        counts = (self._counts.get(t.id, 0) for t in self._tiles)
        return {
            "tiles": len(self._tiles),
            "fetched_last_10min": sum(1 for a in ages if a <= _RECENT_S),
            "median_age_s": float(median(ages)) if ages else 0.0,
            "demand_rps": round(demand_rps(counts), 4),
            "budget_rps": BUDGET_RPS,
            "stretch": round(median(self._picked), 3) if self._picked else None,
        }
