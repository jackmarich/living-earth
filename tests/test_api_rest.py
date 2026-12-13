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

    live = LiveState()
    body = RightNow(live).compute()
    assert body["fires"] == {
        "cells": 0, "detections_24h": 0, "by_region": {name: 0 for name, _ in load_regions()},
    }  # fmt: skip
    t = NOW - timedelta(hours=1)
    live.apply(Event(
        source="firms", kind="fire", entity_id="k", observed_at=t, received_at=t,
        lon=2.35, lat=48.85, attrs={"frp": 3.0},
    ))  # fmt: skip
    rn = RightNow(live)
    assert rn.compute()["fires"]["by_region"]["Europe"] == 1
