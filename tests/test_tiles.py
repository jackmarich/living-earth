import bisect
import math
import random
from datetime import UTC, datetime, timedelta

import pytest

from collectors.tiles import RADIUS_KM, Tile, TileScheduler, due_interval_s, make_tiles

T0 = datetime(2026, 12, 12, tzinfo=UTC)


def haversine_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0 * math.asin(math.sqrt(a))


def test_tiles_cover_random_sample_with_margin():
    """20,000 seeded random points: nearest centre within 98% of the radius."""
    rng = random.Random(20261212)
    rows: dict[float, list[float]] = {}
    for t in make_tiles():
        rows.setdefault(t.lat, []).append(t.lon)
    for lons in rows.values():
        lons.sort()
    row_lats = sorted(rows)
    worst = 0.0
    for _ in range(20_000):
        lat, lon = rng.uniform(-60, 75), rng.uniform(-180, 180)
        best = math.inf
        for row_lat in row_lats:
            if abs(row_lat - lat) > 8:
                continue
            lons = rows[row_lat]
            k = bisect.bisect_left(lons, lon)
            for i in (k - 2, k - 1, k, k + 1):
                best = min(best, haversine_km(lat, lon, row_lat, lons[i % len(lons)]))
        worst = max(worst, best)
    assert worst <= 0.98 * RADIUS_KM


def test_tile_count_reasonable():
    assert 500 <= len(make_tiles()) <= 1200


def test_tile_lons_normalized():
    assert all(-180 <= t.lon < 180 for t in make_tiles())


def test_tile_ids_unique():
    tiles = make_tiles()
    assert len({t.id for t in tiles}) == len(tiles)


@pytest.mark.parametrize(
    "count,expected", [(0, 1800), (1, 600), (9, 600), (10, 300), (49, 300), (50, 120)]
)
def test_due_intervals(count, expected):
    assert due_interval_s(count) == expected


TILES = [Tile("a", 0, 0), Tile("b", 0, 10), Tile("c", 0, 20)]


def test_never_fetched_ranked_by_closeness_to_lat_40():
    tiles = [Tile("a", -30, 0), Tile("b", 35, 0), Tile("c", 60, 0)]
    s = TileScheduler(tiles, start=T0)
    assert s.next_tile(T0).id == "b"
    s.record("b", T0, 0)
    assert s.next_tile(T0 + timedelta(seconds=1)).id == "c"  # |60-40| < |-30-40|


def test_never_fetched_ties_break_by_id():
    assert TileScheduler(list(reversed(TILES)), start=T0).next_tile(T0).id == "a"


def test_first_ever_start_picks_tile_near_lat_40():
    tiles = make_tiles()
    first = TileScheduler(tiles, start=T0).next_tile(T0)
    assert abs(first.lat - 40) <= min(abs(t.lat - 40) for t in tiles) + 1e-9


def test_restored_busy_tile_comes_before_unknown_tile():
    s = TileScheduler([Tile("a", 40, 0), Tile("b", 70, 0)], start=T0)
    assert s.restore("b", T0 - timedelta(seconds=300), 80)  # busy, 2.5x overdue
    assert s.next_tile(T0).id == "b"


def test_restore_ignores_unknown_tile_id():
    assert TileScheduler(TILES, start=T0).restore("zzz", T0, 5) is False


def test_never_fetched_outranked_by_busy_tile_3x_overdue():
    s = TileScheduler([Tile("a", 40, 0), Tile("b", 70, 0)], start=T0)
    s.record("b", T0, 80)
    now = T0 + timedelta(
        seconds=360
    )  # 3 x 120 s; the unknown tile scores 2160/1800 = 1.2
    assert s.next_tile(now).id == "b"


def test_busy_before_quiet():
    s = TileScheduler(TILES[:2], start=T0)
    s.record("a", T0, 0)
    s.record("b", T0, 80)
    assert s.next_tile(T0 + timedelta(seconds=600)).id == "b"


def test_overdue_ratio_beats_age():
    s = TileScheduler(TILES[:2], start=T0)
    s.record("a", T0, 0)  # 1800 s interval, 1000 s old: 0.56
    s.record("b", T0 + timedelta(seconds=500), 80)  # 120 s interval, 500 s old: 4.2
    assert s.next_tile(T0 + timedelta(seconds=1000)).id == "b"


def test_equal_scores_break_by_id():
    s = TileScheduler(TILES[:2], start=T0)
    s.record("b", T0, 5)
    s.record("a", T0, 5)
    assert s.next_tile(T0 + timedelta(seconds=60)).id == "a"


def test_failure_moves_on_but_keeps_count():
    s = TileScheduler(TILES[:2], start=T0)
    s.record("a", T0, 80)
    s.record("b", T0, 80)
    s.record_failure("a", T0 + timedelta(seconds=100))
    assert s.next_tile(T0 + timedelta(seconds=110)).id == "b"
    s.record("b", T0 + timedelta(seconds=110), 0)
    assert (
        s.next_tile(T0 + timedelta(seconds=230)).id == "a"
    )  # a kept its busy 120 s interval


def test_coverage_counts():
    s = TileScheduler(TILES, start=T0)
    assert s.coverage(T0) == {"tiles": 3, "fetched_last_10min": 0, "median_age_s": 0.0}
    s.record("a", T0 - timedelta(seconds=1000), 1)
    s.record("b", T0 - timedelta(seconds=100), 1)
    cov = s.coverage(T0)
    assert cov["tiles"] == 3
    assert cov["fetched_last_10min"] == 1
    assert cov["median_age_s"] == 550.0
