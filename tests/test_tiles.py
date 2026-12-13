import math
from datetime import UTC, datetime, timedelta

import pytest

from collectors.tiles import RADIUS_KM, Tile, TileScheduler, due_interval_s, make_tiles

T0 = datetime(2026, 12, 12, tzinfo=UTC)


def haversine_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a))


def test_tiles_cover_sample():
    tiles = make_tiles()
    for lat in range(-60, 76):
        near = [t for t in tiles if abs(t.lat - lat) < 10]
        for lon in range(-180, 180):
            assert min(haversine_km(lat, lon, t.lat, t.lon) for t in near) <= RADIUS_KM, (lat, lon)


def test_tile_count_reasonable():
    assert 500 <= len(make_tiles()) <= 1200


def test_tile_lons_normalized():
    assert all(-180 <= t.lon < 180 for t in make_tiles())


def test_tile_ids_unique():
    tiles = make_tiles()
    assert len({t.id for t in tiles}) == len(tiles)


@pytest.mark.parametrize("count,expected", [(0, 1800), (1, 600), (9, 600), (10, 300), (49, 300), (50, 120)])
def test_due_intervals(count, expected):
    assert due_interval_s(count) == expected


TILES = [Tile("a", 0, 0), Tile("b", 0, 10), Tile("c", 0, 20)]


def test_never_fetched_first():
    s = TileScheduler(TILES)
    s.record("a", T0, 100)
    assert s.next_tile(T0 + timedelta(hours=5)).id == "b"
    s.record("b", T0, 100)
    assert s.next_tile(T0 + timedelta(hours=5)).id == "c"


def test_never_fetched_ties_break_by_id():
    assert TileScheduler(list(reversed(TILES))).next_tile(T0).id == "a"


def test_busy_before_quiet():
    s = TileScheduler(TILES[:2])
    s.record("a", T0, 0)
    s.record("b", T0, 80)
    assert s.next_tile(T0 + timedelta(seconds=600)).id == "b"


def test_overdue_ratio_beats_age():
    s = TileScheduler(TILES[:2])
    s.record("a", T0, 0)  # 1800 s interval, 1000 s old: 0.56
    s.record("b", T0 + timedelta(seconds=500), 80)  # 120 s interval, 500 s old: 4.2
    assert s.next_tile(T0 + timedelta(seconds=1000)).id == "b"


def test_equal_scores_break_by_id():
    s = TileScheduler(TILES[:2])
    s.record("b", T0, 5)
    s.record("a", T0, 5)
    assert s.next_tile(T0 + timedelta(seconds=60)).id == "a"


def test_failure_moves_on_but_keeps_count():
    s = TileScheduler(TILES[:2])
    s.record("a", T0, 80)
    s.record("b", T0, 80)
    s.record_failure("a", T0 + timedelta(seconds=100))
    assert s.next_tile(T0 + timedelta(seconds=110)).id == "b"
    s.record("b", T0 + timedelta(seconds=110), 0)
    assert s.next_tile(T0 + timedelta(seconds=230)).id == "a"  # a kept its busy 120 s interval


def test_coverage_counts():
    s = TileScheduler(TILES)
    assert s.coverage(T0) == {"tiles": 3, "fetched_last_10min": 0, "median_age_s": 0.0}
    s.record("a", T0 - timedelta(seconds=1000), 1)
    s.record("b", T0 - timedelta(seconds=100), 1)
    cov = s.coverage(T0)
    assert cov["tiles"] == 3
    assert cov["fetched_last_10min"] == 1
    assert cov["median_age_s"] == 550.0
