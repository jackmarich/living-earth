import bisect
import math
import random
from datetime import UTC, datetime, timedelta

import pytest

from collectors.tiles import (
    BUDGET_RPS,
    RADIUS_KM,
    Tile,
    TileScheduler,
    demand_rps,
    due_interval_s,
    make_tiles,
)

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
    "count,expected", [(0, 3600), (1, 450), (9, 450), (10, 300), (49, 300), (50, 150)]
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
    )  # 2.4 x 150 s; the unknown tile scores 3960/3600 = 1.1
    assert s.next_tile(now).id == "b"


def test_busy_before_quiet():
    s = TileScheduler(TILES[:2], start=T0)
    s.record("a", T0, 0)
    s.record("b", T0, 80)
    assert s.next_tile(T0 + timedelta(seconds=600)).id == "b"


def test_overdue_ratio_beats_age():
    s = TileScheduler(TILES[:2], start=T0)
    s.record("a", T0, 0)  # 3600 s interval, 1000 s old: 0.28
    s.record("b", T0 + timedelta(seconds=500), 80)  # 150 s interval, 500 s old: 3.3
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
    )  # a kept its busy 150 s interval


def test_coverage_counts():
    s = TileScheduler(TILES, start=T0)
    cov = s.coverage(T0)
    assert {k: cov[k] for k in ("tiles", "fetched_last_10min", "median_age_s")} == {
        "tiles": 3,
        "fetched_last_10min": 0,
        "median_age_s": 0.0,
    }
    s.record("a", T0 - timedelta(seconds=1000), 1)
    s.record("b", T0 - timedelta(seconds=100), 1)
    cov = s.coverage(T0)
    assert cov["tiles"] == 3
    assert cov["fetched_last_10min"] == 1
    assert cov["median_age_s"] == 550.0


# The dev run's tile mix (see the final fix report): 43 tiles with >= 50 aircraft,
# 37 with 10-49, 45 with 1-9, the rest of the 1,180 empty.
DEV_MIX = [80] * 43 + [20] * 37 + [5] * 45


def test_steady_state_demand_fits_the_request_budget():
    n_tiles = len(make_tiles())
    counts = DEV_MIX + [0] * (n_tiles - len(DEV_MIX))
    demand = demand_rps(counts)
    # 43/150 + 37/300 + 45/450 + 1055/3600 = 0.803 req/s
    assert demand == pytest.approx(0.803, abs=0.002)
    assert demand <= BUDGET_RPS == 0.85
    assert BUDGET_RPS < 1 / 1.1  # what a 1.1 s fixed-rate cadence can deliver


def test_sparse_tiles_refresh_well_inside_the_aircraft_expiry():
    from api.live_state import AIRCRAFT_TTL_S

    assert due_interval_s(1) <= AIRCRAFT_TTL_S / 2


def test_never_fetched_tile_is_due_like_an_empty_one():
    s = TileScheduler(TILES[:1], start=T0)
    assert s.next_score(T0) == pytest.approx(1.0)


def test_coverage_reports_demand_and_stretch():
    s = TileScheduler(TILES, start=T0)
    s.record("a", T0, 80)
    s.record("b", T0, 5)
    cov = s.coverage(T0)
    assert cov["demand_rps"] == pytest.approx(1 / 150 + 1 / 450 + 1 / 3600, abs=1e-4)
    assert cov["budget_rps"] == BUDGET_RPS
    assert cov["stretch"] is None  # no picks yet
    # Picking tiles 2x overdue: intervals are being stretched 2x.
    s.record("a", T0 - timedelta(seconds=300), 80)
    t = T0
    for _ in range(3):
        tile = s.next_tile(t)
        s.record(tile.id, t, 80)
        s.record("a", t - timedelta(seconds=300), 80)
    assert s.coverage(t)["stretch"] == pytest.approx(2.0)
