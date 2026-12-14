"""REST endpoints that work without Docker: regions, right-now stats, degraded status."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import fakeredis.aioredis
import pytest
from shapely.geometry import LinearRing
from starlette.testclient import TestClient

from api.main import create_app
from api.stats import RightNow, load_regions
from shared.events import Event

NOW = datetime.now(UTC)
DEAD_DB = "postgresql://nobody:x@127.0.0.1:1/none"


def plane(eid: str, lon: float, lat: float) -> Event:
    return Event(
        source="adsbfi", kind="aircraft", entity_id=eid, observed_at=NOW, received_at=NOW,
        lon=lon, lat=lat, alt_m=1.0, speed_ms=2.0, heading_deg=3.0, attrs={"callsign": "X"},
    )  # fmt: skip


def quake(eid: str, mag: float, age_h: float) -> Event:
    t = NOW - timedelta(hours=age_h)
    return Event(
        source="usgs", kind="earthquake", entity_id=eid, observed_at=t, received_at=t,
        lon=1.0, lat=2.0, attrs={"mag": mag, "place": f"P{eid}", "depth_km": 3.0},
    )  # fmt: skip


@pytest.fixture
def app():
    return create_app(tail=False, seed=False, database_url=DEAD_DB)


def test_regions_are_small_valid_counter_clockwise():
    regions = load_regions()
    assert 5 <= len(regions) <= 8
    for name, geom in regions:
        assert geom.is_valid, name
        for poly in getattr(geom, "geoms", [geom]):
            ring = LinearRing(poly.exterior.coords)
            assert ring.is_ccw, name
            assert len(poly.exterior.coords) - 1 <= 20, name


def test_stats_now_regions_including_antimeridian_and_quake_window(app):
    live = app.state.live
    for e in [plane("a", 2.35, 48.85), plane("b", 179.0, 30.0), plane("c", -179.0, 30.0),
              plane("d", 0.0, -80.0)]:  # fmt: skip
        live.apply(e)
    for e in [
        quake("q1", 4.0, 1),
        quake("q2", 6.1, 5),
        quake("q3", 5.0, 20),
        quake("old", 8.0, 30),
    ]:
        live.apply(e)
    with TestClient(app) as c:
        body = c.get("/api/stats/now").json()
    assert body["aircraft"] == 4
    assert body["earthquakes_24h"] == 3
    assert body["largest_quake_24h"]["id"] == "q2"
    by = {r["name"]: r["aircraft"] for r in body["regions"]}
    assert by["Europe"] == 1 and by["North Pacific"] == 2
    assert sum(by.values()) == 3  # the polar plane is in no region


def test_stats_now_is_cached_for_10s():
    from api.live_state import LiveState

    live = LiveState()
    rn = RightNow(live)
    assert rn.compute()["aircraft"] == 0
    live.apply(plane("a", 2.35, 48.85))
    assert rn.compute()["aircraft"] == 0  # cached
    rn._cached = (rn._cached[0] - 11, rn._cached[1])  # type: ignore[index]
    assert rn.compute()["aircraft"] == 1


def test_status_without_postgres_still_returns_redis_fields(app):
    with TestClient(app) as c:
        r = fakeredis.aioredis.FakeRedis()
        app.state.redis = r

        async def seed() -> None:
            await r.set("stats:events_total", 12)
            await r.set("stats:events_total:usgs", 5)
            await r.hset(
                "health:usgs", mapping={"last_ok_at": "2026-12-12T00:00:00+00:00"}
            )
            await r.hset(
                "health:adsbfi",
                mapping={
                    "tiles": 40,
                    "fetched_last_10min": 9,
                    "median_age_s": 123.5,
                    "demand_rps": 0.8031,
                    "budget_rps": 0.85,
                    "stretch": 1.4,
                },
            )

        c.portal.call(seed)  # type: ignore[union-attr]
        res = c.get("/api/status")
    assert res.status_code == 200
    b = res.json()
    assert b["events_total"] == 12
    assert b["events_total_by_source"] == {
        "usgs": 5,
        "adsbfi": 0,
        "openwaters": 0,
        "firms": 0,
        "gdacs": 0,
    }
    assert b["db_size_bytes"] is None
    assert b["flight_coverage"] == {
        "tiles": 40,
        "fetched_last_10min": 9,
        "median_age_s": 123.5,
        "demand_rps": 0.8031,
        "budget_rps": 0.85,
        "stretch": 1.4,
    }
    feeds = {f["source"]: f for f in b["feeds"]}
    assert feeds["usgs"]["last_ok_at"] == "2026-12-12T00:00:00+00:00"
    assert (
        feeds["usgs"]["errors_24h"] is None and feeds["usgs"]["events_per_min"] is None
    )


def test_entity_without_postgres(app):
    app.state.live.apply(plane("abc", 1.0, 2.0))
    with TestClient(app) as c:
        assert c.get("/api/entity/aircraft/abc").status_code == 503
        assert (
            c.get("/api/entity/aircraft/nope").status_code == 404
        )  # unknown: no DB needed
        assert c.get("/api/entity/earthquake/us1").status_code == 503


def test_healthz_503_names_failed_checks(app):
    with TestClient(app) as c:
        app.state.redis = fakeredis.aioredis.FakeRedis()
        res = c.get("/api/healthz")
    assert res.status_code == 503
    assert res.json()["failed"] == ["postgres"]


def test_status_without_redis_degrades_redis_fields_to_null():
    app = create_app(
        tail=False, seed=False, database_url=DEAD_DB, redis_url="redis://127.0.0.1:1/0"
    )
    with TestClient(app) as c:
        res = c.get("/api/status")
    assert res.status_code == 200
    b = res.json()
    assert b["events_total"] is None and b["events_today"] is None
    assert b["events_total_by_source"] == dict.fromkeys(
        ["usgs", "adsbfi", "openwaters", "firms", "gdacs"]
    )
    assert b["flight_coverage"]["tiles"] is None
    assert all(f["last_ok_at"] is None for f in b["feeds"])
    assert isinstance(b["uptime_s"], int)


def test_status_reports_events_ingested_today(app):
    from shared.streams import day_key

    with TestClient(app) as c:
        r = fakeredis.aioredis.FakeRedis()
        app.state.redis = r

        async def seed() -> None:
            await r.set("stats:events_total", 100)
            await r.set(day_key(datetime.now(UTC)), 7)
            await r.set(day_key(datetime.now(UTC) - timedelta(days=1)), 50)

        c.portal.call(seed)  # type: ignore[union-attr]
        b = c.get("/api/status").json()
    assert b["events_total"] == 100 and b["events_today"] == 7


def test_status_is_cached_briefly(app):
    with TestClient(app) as c:
        r = fakeredis.aioredis.FakeRedis()
        app.state.redis = r
        c.portal.call(r.set, "stats:events_total", 1)  # type: ignore[union-attr]
        assert c.get("/api/status").json()["events_total"] == 1
        c.portal.call(r.set, "stats:events_total", 2)  # type: ignore[union-attr]
        assert c.get("/api/status").json()["events_total"] == 1  # cached
        app.state.status_cache.expire()
        assert c.get("/api/status").json()["events_total"] == 2


def test_stats_now_fires_without_db():
    from api.live_state import LiveState
    from api.stats import FIRE_REGIONS_PATH, OTHER

    FIRE_REGION_NAMES = [n for n, _ in load_regions(FIRE_REGIONS_PATH)] + [OTHER]

    live = LiveState()
    body = RightNow(live).compute()
    assert body["fires"] == {
        "cells": 0, "detections_24h": 0, "by_region": {name: 0 for name in FIRE_REGION_NAMES},
    }  # fmt: skip
    t = NOW - timedelta(hours=1)
    live.apply(Event(
        source="firms", kind="fire", entity_id="k", observed_at=t, received_at=t,
        lon=2.35, lat=48.85, attrs={"frp": 3.0},
    ))  # fmt: skip
    rn = RightNow(live)
    by = rn.compute()["fires"]["by_region"]
    assert by["Europe"] == 1 and sum(by.values()) == 1


def test_fire_regions_cover_the_world():
    from api.stats import FIRE_REGIONS_PATH, OTHER, assign_regions

    regions = load_regions(FIRE_REGIONS_PATH)
    names = [n for n, _ in regions]
    assert names == [
        "Middle East", "South Asia", "Russia & Central Asia", "East Asia", "Southeast Asia",
        "Africa", "Europe", "Central America & Caribbean", "Australia & Oceania",
        "North America", "South America",
    ]  # fmt: skip
    for _, geom in regions:
        assert geom.is_valid
    places = {
        "Europe": [(2.35, 48.85), (-3.7, 40.4), (24.9, 60.2), (25.1, 35.3)],  # .. Crete
        "Africa": [(3.4, 6.5), (36.8, -1.3), (31.2, 30.0), (10.2, 36.8), (47.5, -18.9)],
        "Middle East": [(46.7, 24.7), (51.4, 35.7), (32.9, 39.9), (44.4, 33.3), (39.2, 21.5)],
        "South Asia": [(77.2, 28.6), (67.0, 24.9), (90.4, 23.8), (69.2, 34.5)],
        "Russia & Central Asia": [(37.6, 55.75), (82.9, 55.0), (69.3, 41.3), (135.1, 63.0)],
        "East Asia": [(116.4, 39.9), (139.7, 35.7), (127.0, 37.5), (106.9, 47.9), (110.3, 20.0)],
        "Southeast Asia": [(106.8, -6.2), (100.5, 13.75), (121.0, 14.6), (96.1, 16.8)],
        "North America": [(-99.1, 19.4), (-74.0, 40.7), (-123.1, 49.3), (-80.2, 25.8), (-51.7, 64.2)],
        "Central America & Caribbean": [(-82.4, 23.1), (-90.5, 14.6), (-79.5, 9.0), (-77.3, 25.0)],
        "South America": [(-46.6, -23.5), (-74.1, 4.7), (-58.4, -34.6), (-66.9, 10.5)],
        "Australia & Oceania": [(151.2, -33.9), (174.8, -36.8), (147.2, -9.4), (-155.3, 19.4)],
    }  # fmt: skip
    for region, pts in places.items():
        got = assign_regions(regions, [p[0] for p in pts], [p[1] for p in pts])
        assert got[region] == len(pts), (region, {k: v for k, v in got.items() if v})
    # open ocean and Antarctica are "Other"
    got = assign_regions(regions, [-30.0, 0.0, -140.0], [-40.0, -80.0, 45.0])
    assert got[OTHER] == 3 and sum(got.values()) == 3


def test_fire_fixture_cells_all_land_in_a_named_region():
    from api.live_state import LiveState
    from collectors.firms import parse_csv
    from tests.test_firms import FIXTURE

    live = LiveState(clock=lambda: 0.0)
    for e in parse_csv(FIXTURE, NOW):
        live.apply(e)
    body = RightNow(live).compute()["fires"]
    assert body["cells"] > 50
    assert body["by_region"]["Other"] == 0
    assert sum(body["by_region"].values()) == body["cells"]
    assert (
        body["by_region"]["Africa"] > 0 and body["by_region"]["Australia & Oceania"] > 0
    )


def storm_event(eid: str = "1001338") -> Event:
    return Event(
        source="gdacs", kind="storm", entity_id=eid, observed_at=NOW, received_at=NOW,
        lon=127.4, lat=31.2,
        attrs={"name": "CHAMPI-26", "alert": "Red", "wind_kmh": 296.3, "updated": NOW.isoformat(),
               "past": [[127.4, 31.2, NOW.timestamp(), None]], "forecast": [], "cone": None},
    )  # fmt: skip


def test_storms_active_and_live_entity_without_postgres(app):
    with TestClient(app) as c:
        assert c.get("/api/storms/active").json() == []  # the normal case
        app.state.live.apply(storm_event())
        active = c.get("/api/storms/active").json()
        assert [s["id"] for s in active] == ["1001338"]
        assert active[0]["name"] == "CHAMPI-26" and active[0]["past"]
        body = c.get("/api/entity/storm/1001338").json()
        assert body == active[0]
        # not live: only the database knows, and it is down
        assert c.get("/api/entity/storm/other").status_code == 503


DETECTORS = ["emergency", "circling", "dark_ship", "port_congestion"]


def test_status_lists_analytics_detectors_from_the_health_hash(app):
    with TestClient(app) as c:
        r = fakeredis.aioredis.FakeRedis()
        app.state.redis = r

        async def seed() -> None:
            await r.hset(
                "health:analytics",
                mapping={
                    "circling.interval_s": "120.0",
                    "circling.duration_ms": "850",
                    "circling.last_ok_at": "2026-12-13T12:00:00+00:00",
                    "circling.last_n": "3",
                    "circling.last_error_at": "2026-12-13T11:00:00+00:00",
                    "circling.last_error": "timeout",
                },
            )

        c.portal.call(seed)  # type: ignore[union-attr]
        b = c.get("/api/status").json()
    [comp] = b["components"]
    assert comp["name"] == "analytics"
    assert [d["name"] for d in comp["detectors"]] == DETECTORS
    circ = comp["detectors"][1]
    assert circ == {
        "name": "circling",
        "interval_s": 120.0,
        "last_ok_at": "2026-12-13T12:00:00+00:00",
        "last_error_at": "2026-12-13T11:00:00+00:00",
        "last_error": "timeout",
        "last_n": 3,
        "duration_ms": 850,
    }
    quiet = comp["detectors"][0]
    assert quiet["last_ok_at"] is None and quiet["interval_s"] is None


def test_status_detectors_are_empty_when_redis_is_down():
    app = create_app(
        tail=False, seed=False, database_url=DEAD_DB, redis_url="redis://127.0.0.1:1/0"
    )
    with TestClient(app) as c:
        b = c.get("/api/status").json()
    [comp] = b["components"]
    assert [d["name"] for d in comp["detectors"]] == DETECTORS
    assert all(
        d["last_ok_at"] is None and d["last_n"] is None for d in comp["detectors"]
    )
