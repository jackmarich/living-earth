import itertools
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fakeredis.aioredis
import httpx
import pytest
import respx

from collectors.mvt import decode_points
from collectors.openwaters import (
    BASE_Z,
    MAX_Z,
    REQUEST_SPACING_S,
    USER_AGENT,
    ShipThrottle,
    VesselTileScheduler,
    due_interval_s,
    fetch_tile,
    looks_thinned,
    make_collector,
    parse_tile,
    tile_to_lonlat,
)
from collectors.runtime import UpstreamError
from shared.events import Event
from tests.test_mvt import feature, layer, moveto, tile

FIXTURE = (
    Path(__file__).parent / "fixtures" / "openwaters_tile_5_16_10.mvt"
).read_bytes()
NOW = datetime(2026, 12, 13, 12, tzinfo=UTC)
TILE_RE = r"https://ais\.openwaters\.io/v1/vessels/tiles/\d+/\d+/\d+.*"


def tile_url(z, x, y):
    return f"https://ais.openwaters.io/v1/vessels/tiles/{z}/{x}/{y}"


def make_tile(*feats: dict, extent: int = 4096) -> bytes:
    """Each feat: {"x", "y", **properties}."""
    keys: list[str] = []
    values: list = []
    out = []
    for f in feats:
        tags = []
        for k, v in f.items():
            if k in ("x", "y"):
                continue
            if k not in keys:
                keys.append(k)
            values.append(v)
            tags += [keys.index(k), len(values) - 1]
        out.append(feature(tags, moveto([(f["x"], f["y"])])))
    return tile(layer("vessels", out, keys, values, extent=extent))


def ship(mmsi=123456789, x=2048, y=2048, **props):
    base = {
        "x": x,
        "y": y,
        "mmsi": mmsi,
        "kind": "vessel",
        "source": "aishub",
        "age_s": 10,
        "sog": 10.0,
    }
    return base | props


# --- projection -------------------------------------------------------------------


def test_tile_centre_of_world_is_origin():
    lon, lat = tile_to_lonlat(0, 0, 0, 2048, 2048, 4096)
    assert lon == pytest.approx(0, abs=1e-9) and lat == pytest.approx(0, abs=1e-9)


@pytest.mark.parametrize(
    "px,py,lon,lat",
    [
        (0, 0, -180, 85.0511),
        (4096, 0, 180, 85.0511),
        (0, 4096, -180, -85.0511),
        (4096, 4096, 180, -85.0511),
    ],
)
def test_world_tile_corners(px, py, lon, lat):
    got = tile_to_lonlat(0, 0, 0, px, py, 4096)
    assert got == pytest.approx((lon, lat), abs=1e-4)


def test_tile_corner_at_zoom_5():
    # 5/16/10: west edge is lon 0, north edge is lat 55.776573
    assert tile_to_lonlat(5, 16, 10, 0, 0, 4096) == pytest.approx(
        (0.0, 55.776573), abs=1e-5
    )
    assert tile_to_lonlat(5, 16, 10, 4096, 4096, 4096) == pytest.approx(
        (11.25, 48.922499), abs=1e-5
    )


# --- parse_tile on the real fixture ---------------------------------------------


def fixture_events():
    return {e.entity_id: e for e in parse_tile(FIXTURE, 5, 16, 10, NOW)}


def test_fixture_keeps_only_fresh_vessels_inside_the_tile():
    extent, points = decode_points(FIXTURE, "vessels")
    want = {
        str(p["mmsi"])
        for x, y, p in points
        if p["kind"] == "vessel"
        and p["age_s"] <= 1800
        and 0 <= x < extent
        and 0 <= y < extent
    }
    events = parse_tile(FIXTURE, 5, 16, 10, NOW)
    assert len(want) > 500
    assert {e.entity_id for e in events} == want
    assert len(events) == len(want)
    for e in events:
        assert (e.source, e.kind) == ("openwaters", "vessel")
        assert e.entity_id.isdigit()
        assert 0.0 <= e.lon <= 11.25 and 48.922499 <= e.lat <= 55.776573
        assert NOW - timedelta(seconds=1800) <= e.observed_at <= NOW
        assert e.received_at == NOW


def test_fixture_units_and_attrs():
    e = fixture_events()[
        "205166000"
    ]  # aishub, age 192 s, sog 8.7 kn, heading 42, cog 45.2
    assert e.observed_at == NOW - timedelta(seconds=192)
    assert e.speed_ms == pytest.approx(8.7 * 0.514444, rel=1e-6)
    assert e.heading_deg == 42
    assert e.alt_m is None
    assert e.attrs == {
        "name": "VAN EYCK Z53",
        "type": 30,
        "class": "A",
        "flag": "BE",
        "length": 38,
        "beam": 9,
        "nav_status": 0,
        "upstream": "aishub",
    }


def test_fixture_heading_falls_back_to_cog():
    _, points = decode_points(FIXTURE, "vessels")
    events = fixture_events()
    checked = 0
    for _, _, p in points:
        e = events.get(str(p["mmsi"]))
        if e is None:
            continue
        h = p.get("heading")
        if h is not None and 0 <= h < 360:
            assert e.heading_deg == h
        elif p.get("cog") is not None and 0 <= p["cog"] < 360:
            assert e.heading_deg == pytest.approx(p["cog"])
            checked += 1
        else:
            assert e.heading_deg is None
    assert checked > 0


# --- parse_tile on hand-built tiles ---------------------------------------------------


@pytest.mark.parametrize(
    "props,heading",
    [
        ({"heading": 511, "cog": 90.5}, 90.5),
        ({"heading": 359, "cog": 90.5}, 359),
        ({"cog": 360.0}, None),
        ({"heading": -1}, None),
        ({}, None),
    ],
)
def test_heading_rules(props, heading):
    (e,) = parse_tile(make_tile(ship(**props)), 0, 0, 0, NOW)
    assert e.heading_deg == heading


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "base"},
        {"kind": "aton"},
        {"kind": None},
        {"age_s": 1801},
        {"age_s": None},
        {"mmsi": None},
        {"mmsi": 0},
        {"mmsi": "123456789"},
        {"mmsi": True},
        {"mmsi": 10**10},
        {"x": -1},
        {"x": 4096},
        {"y": 5000},
    ],
)
def test_bad_features_are_dropped_good_kept(bad):
    feats = [
        ship(mmsi=111, **{k: v for k, v in bad.items() if k in ("x", "y")}),
        ship(mmsi=222),
    ]
    props = {k: v for k, v in bad.items() if k not in ("x", "y")}
    for k, v in props.items():
        if v is None:
            feats[0].pop(k, None)
        else:
            feats[0][k] = v
    assert [e.entity_id for e in parse_tile(make_tile(*feats), 0, 0, 0, NOW)] == ["222"]


def test_missing_optional_fields_are_left_out():
    (e,) = parse_tile(
        make_tile({"x": 1, "y": 1, "mmsi": 5, "kind": "vessel", "age_s": 0}),
        0,
        0,
        0,
        NOW,
    )
    assert e.speed_ms is None and e.heading_deg is None and e.attrs == {}


def test_empty_tile_parses_to_nothing():
    assert parse_tile(b"", 4, 0, 0, NOW) == []


def test_garbage_raises_value_error():
    with pytest.raises(ValueError):
        parse_tile(b"\x1a\xff\xff", 4, 0, 0, NOW)


# --- thinning detection -------------------------------------------------------------------


def test_thinned_signature_is_one_point_per_64_unit_cell():
    grid = [
        (x * 64 + 5, y * 64 + 7, {}) for x in range(20) for y in range(15)
    ]  # 300 points, one per cell
    assert looks_thinned(grid, 4096)
    clustered = [*grid, (6, 8, {})]  # two in one cell: not thinned
    assert not looks_thinned(clustered, 4096)
    assert not looks_thinned(grid[:150], 4096)  # too few to tell
    assert not looks_thinned(
        [(4096 + i * 64, 0, {}) for i in range(300)], 4096
    )  # buffer points don't count


def test_real_fixture_tile_is_detected_as_thinned():
    # The fixture (5/16/10, fetched without filters) is thinned: no 64-unit cell holds two vessels.
    extent, points = decode_points(FIXTURE, "vessels")
    assert looks_thinned(points, extent)


# --- scheduler ------------------------------------------------------------------------------


def leaves(s):
    return set(s.tiles())


def test_base_grid_is_zoom_4():
    s = VesselTileScheduler(start=NOW)
    assert BASE_Z == 4 and MAX_Z == 8
    assert len(leaves(s)) == 256 and all(z == 4 for z, _, _ in leaves(s))


@pytest.mark.parametrize(
    "count,expected", [(0, 1800), (1, 300), (199, 300), (200, 120), (5000, 120)]
)
def test_due_intervals(count, expected):
    assert due_interval_s(count) == expected


def test_busy_tile_splits_into_four_children():
    s = VesselTileScheduler(start=NOW)
    s.record((4, 8, 5), NOW, 1950)
    assert (4, 8, 5) not in leaves(s)
    kids = {(5, 16, 10), (5, 17, 10), (5, 16, 11), (5, 17, 11)}
    assert kids <= leaves(s) and len(leaves(s)) == 259
    # the children are due at once, ahead of the never-fetched base tiles
    assert s.next_tile(NOW) in kids


def test_thinned_tile_splits_even_when_small():
    s = VesselTileScheduler(start=NOW)
    s.record((4, 8, 5), NOW, 600, thinned=True)
    assert (4, 8, 5) not in leaves(s) and (5, 16, 10) in leaves(s)


def test_no_split_below_threshold():
    s = VesselTileScheduler(start=NOW)
    s.record((4, 8, 5), NOW, 1899)
    assert (4, 8, 5) in leaves(s)


def test_never_splits_beyond_max_zoom():
    s = VesselTileScheduler(start=NOW)
    key = (4, 8, 5)
    for _ in range(5):
        s.record(key, NOW, 1950)
        z, x, y = key
        key = (z + 1, 2 * x, 2 * y) if z < MAX_Z else key
    assert key == (8, 128, 80) and key in leaves(s)
    assert max(z for z, _, _ in leaves(s)) == 8


def _split_and_fetch(s, counts, thinned=(False, False, False, False), at=NOW):
    s.record((4, 8, 5), at, 1950)
    kids = [(5, 16, 10), (5, 17, 10), (5, 16, 11), (5, 17, 11)]
    for k, n, t in zip(kids, counts, thinned, strict=True):
        s.record(k, at, n, thinned=t)
    return kids


def test_children_merge_back_below_400():
    s = VesselTileScheduler(start=NOW)
    _split_and_fetch(s, [100, 100, 100, 99])
    assert (4, 8, 5) in leaves(s) and (5, 16, 10) not in leaves(s)
    assert len(leaves(s)) == 256


@pytest.mark.parametrize(
    "counts,thinned",
    [
        ([100, 100, 100, 100], (False,) * 4),
        ([10, 10, 10, 10], (True, False, False, False)),
    ],
)
def test_children_stay_split(counts, thinned):
    s = VesselTileScheduler(start=NOW)
    _split_and_fetch(s, counts, thinned)
    assert (4, 8, 5) not in leaves(s)


def test_no_merge_until_every_child_is_fetched():
    s = VesselTileScheduler(start=NOW)
    s.record((4, 8, 5), NOW, 1950)
    for k in [(5, 16, 10), (5, 17, 10), (5, 16, 11)]:
        s.record(k, NOW, 0)
    assert (4, 8, 5) not in leaves(s)
    s.record((5, 17, 11), NOW, 0)
    assert (4, 8, 5) in leaves(s)


def test_no_merge_while_a_sibling_is_split_deeper():
    s = VesselTileScheduler(start=NOW)
    s.record((4, 8, 5), NOW, 1950)
    s.record((5, 16, 10), NOW, 1950)  # split again
    for k in [(5, 17, 10), (5, 16, 11), (5, 17, 11)]:
        s.record(k, NOW, 0)
    assert (4, 8, 5) not in leaves(s) and (6, 32, 20) in leaves(s)


def test_cadence_tiers():
    s = VesselTileScheduler(start=NOW)
    for k in list(leaves(s)):
        s.record(k, NOW, 0)
    s.record((4, 0, 0), NOW, 250)
    s.record((4, 1, 0), NOW, 50)
    assert s.seconds_until_due(NOW) == pytest.approx(120)
    assert s.next_tile(NOW + timedelta(seconds=121)) == (4, 0, 0)
    t = NOW + timedelta(seconds=121)
    s.record((4, 0, 0), t, 250)
    assert s.seconds_until_due(t) == pytest.approx(120)  # busy tile again, at 241 s
    t = NOW + timedelta(seconds=241)
    s.record((4, 0, 0), t, 250)
    assert s.seconds_until_due(t) == pytest.approx(59)  # the 1-199 tile, at 300 s
    assert s.next_tile(NOW + timedelta(seconds=300)) == (4, 1, 0)
    s.record((4, 1, 0), NOW + timedelta(seconds=300), 0)
    s.record((4, 0, 0), NOW + timedelta(seconds=300), 0)
    # now every tile is empty: nothing is due until 1,800 s after the first round
    assert s.seconds_until_due(NOW + timedelta(seconds=300)) == pytest.approx(1500)


def test_failed_tile_counts_as_a_visit():
    s = VesselTileScheduler(start=NOW)
    first = s.next_tile(NOW)
    s.record_failure(first, NOW)
    assert s.next_tile(NOW) != first


def test_restore_rebuilds_the_split_tree():
    s = VesselTileScheduler(start=NOW)
    t = NOW - timedelta(seconds=60)
    assert s.restore("6/32/20", t, 700)
    assert s.restore("4/0/0", t, 3)
    assert not s.restore("9/0/0", t, 3)  # beyond max zoom
    assert not s.restore("3/0/0", t, 3)
    assert not s.restore("5/99/0", t, 3)
    got = leaves(s)
    assert (6, 32, 20) in got and (5, 16, 10) not in got and (4, 8, 5) not in got
    assert {
        (6, 33, 20),
        (6, 32, 21),
        (6, 33, 21),
        (5, 17, 10),
        (5, 16, 11),
        (5, 17, 11),
    } <= got
    assert len(got) == 256 + 3 + 3


def test_changes_report_new_and_removed_tiles():
    s = VesselTileScheduler(start=NOW)
    s.record((4, 8, 5), NOW, 1950)
    saved, removed = s.drain_changes()
    assert removed == ["4/8/5"]
    assert "4/8/5" not in saved
    assert s.drain_changes() == ({}, [])


def test_demand_fits_budget_for_a_plausible_world():
    """The 256 base tiles, one in three holding 50 vessels (300 s) and the rest
    empty (1,800 s): demand stays under the 1.8 req/s budget."""
    s = VesselTileScheduler(start=NOW)
    for i, k in enumerate(sorted(leaves(s))):
        s.record(k, NOW, 0 if i % 3 else 50)
    cov = s.coverage(NOW)
    assert cov["tiles"] == 256 and cov["budget_rps"] < 2.0
    assert cov["demand_rps"] < cov["budget_rps"]


# --- emitter --------------------------------------------------------------------------------


def ev(mmsi: str, t: datetime, lon: float = 1.0) -> Event:
    return Event(
        source="openwaters",
        kind="vessel",
        entity_id=mmsi,
        observed_at=t,
        received_at=t,
        lon=lon,
        lat=1.0,
    )


def test_first_sight_is_emitted_at_once():
    th = ShipThrottle(clock=lambda: NOW)
    assert th.admit([ev("1", NOW)]) == [ev("1", NOW)]


def test_newest_of_two_tiles_wins_and_older_is_never_emitted_after():
    th = ShipThrottle(clock=lambda: NOW)
    older, newer = ev("1", NOW - timedelta(seconds=400), lon=1), ev("1", NOW, lon=2)
    assert th.admit([older, newer]) == [newer]  # both tiles in one batch
    assert th.admit([older]) == []  # the other tile, later


def test_re_emit_only_after_300_s():
    th = ShipThrottle(clock=lambda: NOW)
    th.admit([ev("1", NOW)])
    assert th.admit([ev("1", NOW + timedelta(seconds=299))]) == []
    later = ev("1", NOW + timedelta(seconds=300))
    assert th.admit([later]) == [later]
    assert th.admit([ev("1", NOW + timedelta(seconds=310))]) == []


def test_ships_are_throttled_independently():
    th = ShipThrottle(clock=lambda: NOW)
    th.admit([ev("1", NOW)])
    assert th.admit([ev("2", NOW + timedelta(seconds=10))]) == [
        ev("2", NOW + timedelta(seconds=10))
    ]


def test_throttle_forgets_old_ships():
    now = [NOW]
    th = ShipThrottle(clock=lambda: now[0])
    th.admit([ev("1", NOW)])
    now[0] = NOW + timedelta(hours=2)
    th.admit([])
    assert th.size() == 0


# --- fetching ---------------------------------------------------------------------------------


@respx.mock
async def test_fetch_tile_sends_user_agent_and_filters():
    route = respx.get(url__regex=TILE_RE).respond(200, content=FIXTURE)
    async with httpx.AsyncClient() as c:
        result = await fetch_tile(c, (5, 16, 10))
    req = route.calls.last.request
    assert (
        req.headers["user-agent"]
        == USER_AGENT
        == "living-earth/2 (+https://earth.jackmarich.com)"
    )
    assert str(req.url).startswith(tile_url(5, 16, 10) + "?")
    assert req.url.params["kind"] == "vessel" and req.url.params["max_age"] == "1800"
    assert result.raw_count == 1009
    assert result.count == sum(
        1
        for x, y, _ in decode_points(FIXTURE, "vessels")[1]
        if 0 <= x < 4096 and 0 <= y < 4096
    )
    assert result.thinned
    assert len(result.events) > 500


@respx.mock
@pytest.mark.parametrize("status", [429, 500, 503])
async def test_fetch_http_error_is_upstream(status):
    respx.get(url__regex=TILE_RE).respond(status)
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError, match=str(status)):
            await fetch_tile(c, (4, 0, 0))


@respx.mock
async def test_fetch_timeout_is_upstream():
    respx.get(url__regex=TILE_RE).mock(side_effect=httpx.ConnectTimeout("slow"))
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError):
            await fetch_tile(c, (4, 0, 0))


@respx.mock
async def test_fetch_garbage_is_upstream():
    respx.get(url__regex=TILE_RE).respond(200, content=b"<html>nope</html>")
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError):
            await fetch_tile(c, (4, 0, 0))


@respx.mock
@pytest.mark.parametrize("status", [200, 204])
async def test_fetch_empty_tile_is_ok(status):
    respx.get(url__regex=TILE_RE).respond(status, content=b"")
    async with httpx.AsyncClient() as c:
        result = await fetch_tile(c, (4, 0, 0))
    assert result.events == [] and result.count == 0 and not result.thinned


# --- the collector ---------------------------------------------------------------------------------


@respx.mock
async def test_collector_dedups_and_writes_state():
    respx.get(url__regex=TILE_RE).respond(
        200, content=make_tile(ship(1), ship(2, x=10))
    )
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        source, fetch, interval = make_collector(c, redis)
        first = await fetch()
        second = await fetch()  # another tile reporting the same ships: suppressed
    assert source == "openwaters"
    assert sorted(e.entity_id for e in first) == ["1", "2"]
    assert second == []
    health = {
        k.decode(): v.decode()
        for k, v in (await redis.hgetall("health:openwaters")).items()
    }
    assert health["tiles"] == "256" and health["fetched_last_10min"] == "2"
    saved = {
        k.decode(): v.decode()
        for k, v in (await redis.hgetall("tiles:openwaters")).items()
    }
    assert len(saved) == 2 and all(v.split(",")[1] == "2" for v in saved.values())
    assert interval() == REQUEST_SPACING_S  # never-fetched tiles are still due


@respx.mock
async def test_collector_splits_a_thinned_tile_and_persists_it():
    grid = [
        ship(1000 + i, x=(i % 20) * 64 + 3, y=(i // 20) * 64 + 3) for i in range(300)
    ]
    respx.get(url__regex=TILE_RE).mock(
        side_effect=[
            httpx.Response(200, content=make_tile(*grid)),
            httpx.Response(200, content=b""),
        ]
    )
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = make_collector(c, redis)
        await fetch()
        await fetch()  # the next request goes to one of its children
    urls = [str(call.request.url).split("?")[0] for call in respx.calls]
    z, x, y = map(int, urls[0].rsplit("/", 3)[1:])
    kids = {f"{z + 1}/{2 * x + i}/{2 * y + j}" for i in (0, 1) for j in (0, 1)}
    assert urls[1].split("tiles/")[1] in kids
    saved = {k.decode() for k in await redis.hkeys("tiles:openwaters")}
    assert saved == kids  # the split survives a restart


@respx.mock
async def test_collector_restores_tile_state():
    respx.get(url__regex=TILE_RE).respond(200, content=b"")
    redis = fakeredis.aioredis.FakeRedis()
    stale = datetime.now(UTC).timestamp() - 600
    await redis.hset(
        "tiles:openwaters",
        mapping={"6/40/20": f"{stale:.0f},800,0", "junk": "x", "4/1/1": "a,b"},
    )
    async with httpx.AsyncClient() as c:
        _, fetch, _ = make_collector(c, redis)
        await fetch()
    assert str(respx.calls.last.request.url).split("?")[0] == tile_url(6, 40, 20)


@respx.mock
async def test_collector_survives_redis_errors():
    respx.get(url__regex=TILE_RE).respond(200, content=make_tile(ship(1)))

    class Broken:
        async def hgetall(self, *a, **k):
            raise ConnectionError("down")

        hset = hdel = hgetall

    async with httpx.AsyncClient() as c:
        _, fetch, _ = make_collector(c, Broken())
        assert [e.entity_id for e in await fetch()] == ["1"]


@respx.mock
async def test_collector_failed_tile_is_not_retried_immediately():
    route = respx.get(url__regex=TILE_RE).respond(429)
    async with httpx.AsyncClient() as c:
        _, fetch, _ = make_collector(c, fakeredis.aioredis.FakeRedis())
        for _ in range(2):
            with pytest.raises(UpstreamError):
                await fetch()
    assert len({str(call.request.url) for call in route.calls}) == 2


@respx.mock
async def test_requests_start_at_most_twice_a_second():
    clock = [0.0]
    starts: list[float] = []

    def record(request):
        starts.append(clock[0])
        clock[0] += 0.1  # latency
        return httpx.Response(200, content=b"")

    async def fake_sleep(s):
        clock[0] += s

    respx.get(url__regex=TILE_RE).mock(side_effect=record)
    async with httpx.AsyncClient() as c:
        _, fetch, _ = make_collector(
            c, fakeredis.aioredis.FakeRedis(), sleep=fake_sleep, clock=lambda: clock[0]
        )
        for _ in range(5):
            await fetch()
    gaps = [b - a for a, b in itertools.pairwise(starts)]
    assert REQUEST_SPACING_S == 0.5
    assert len(gaps) == 4 and all(g >= 0.5 - 1e-9 for g in gaps)


@respx.mock
async def test_interval_waits_for_the_next_due_tile():
    respx.get(url__regex=TILE_RE).respond(200, content=b"")
    sched = VesselTileScheduler()
    for k in sched.tiles():
        sched.record(k, datetime.now(UTC), 0)
    async with httpx.AsyncClient() as c:
        _, _, interval = make_collector(
            c, fakeredis.aioredis.FakeRedis(), scheduler=sched
        )
        assert 1700 < interval() <= 1800
        assert not math.isnan(interval())


def test_registered():
    from collectors.__main__ import REGISTRY

    assert "openwaters" in REGISTRY
