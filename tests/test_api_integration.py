"""REST endpoints against the dev stack (Postgres on DATABASE_URL, Redis on REDIS_URL)."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio
from starlette.testclient import TestClient

from api.main import create_app
from shared.events import Event
from shared.streams import FetchRecord
from writer.migrate import migrate
from writer.store import store_events, store_fetches

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC).replace(microsecond=0)
ADMIN_URL = os.environ.get(
    "DATABASE_URL", "postgresql://living:living@localhost:5432/living"
)
REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")


@pytest_asyncio.fixture
async def db_url():
    name = f"living_test_{uuid.uuid4().hex[:8]}"
    admin = await asyncpg.connect(ADMIN_URL)
    await admin.execute(f'CREATE DATABASE "{name}"')
    base = ADMIN_URL.rsplit("/", 1)[0]
    c = await asyncpg.connect(f"{base}/{name}")
    await migrate(c)
    await c.close()
    try:
        yield f"{base}/{name}"
    finally:
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        await admin.close()


def make_app(db_url: str):
    return create_app(tail=False, seed=False, database_url=db_url, redis_url=REDIS_URL)


def plane(age_s: float, lon: float) -> Event:
    t = NOW - timedelta(seconds=age_s)
    return Event(
        source="adsbfi", kind="aircraft", entity_id="abc123", observed_at=t, received_at=t,
        lon=lon, lat=40.0, alt_m=1000.0, speed_ms=100.0, heading_deg=45.0,
        attrs={"callsign": "TST1", "on_ground": False},
    )  # fmt: skip


def quake(eid: str, age_h: float, mag: float) -> Event:
    t = NOW - timedelta(hours=age_h)
    return Event(
        source="usgs", kind="earthquake", entity_id=eid, observed_at=t, received_at=t,
        lon=-120.0, lat=35.0,
        attrs={"mag": mag, "place": f"near {eid}", "depth_km": 8.0, "url": "u", "magType": "ml",
               "updated": t.isoformat()},
    )  # fmt: skip


def fetch(
    source: str,
    ok: bool,
    cause: str,
    age_s: float,
    n: int = 0,
    lag: float | None = None,
):
    return FetchRecord(
        source=source, at=NOW - timedelta(seconds=age_s), ok=ok, cause=cause,  # type: ignore[arg-type]
        detail="" if ok else "secret detail", n_events=n, duration_ms=50, lag_s=lag,
    )  # fmt: skip


async def seed(db_url: str, events: list[Event] = (), fetches: list[FetchRecord] = ()):
    c = await asyncpg.connect(db_url)
    try:
        if events:
            await store_events(c, list(events))
        if fetches:
            await store_fetches(c, list(fetches))
    finally:
        await c.close()


async def test_entity_aircraft_with_track(db_url):
    # inserted out of order; 1 h ago is inside the 2 h window, 3 h ago is not
    await seed(
        db_url,
        [plane(60, 3.0), plane(3600, 1.0), plane(300, 2.0), plane(3 * 3600, 0.0)],
    )
    app = make_app(db_url)
    app.state.live.apply(plane(60, 3.0))
    with TestClient(app) as c:
        body = c.get("/api/entity/aircraft/abc123").json()
    assert body["id"] == "abc123" and body["callsign"] == "TST1" and body["lon"] == 3.0
    assert [p[0] for p in body["track"]] == [1.0, 2.0, 3.0]
    ts = [p[2] for p in body["track"]]
    assert ts == sorted(ts) and body["track"][0][1] == 40.0


async def test_entity_404(db_url):
    app = make_app(db_url)
    with TestClient(app) as c:
        assert c.get("/api/entity/aircraft/nope").status_code == 404
        assert c.get("/api/entity/earthquake/nope").status_code == 404


async def test_entity_earthquake(db_url):
    await seed(db_url, [quake("us1", 2, 4.5)])
    with TestClient(make_app(db_url)) as c:
        body = c.get("/api/entity/earthquake/us1").json()
    assert body["id"] == "us1" and body["mag"] == pytest.approx(4.5)
    assert (
        body["place"] == "near us1"
        and body["lon"] == -120.0
        and body["depth_km"] == 8.0
    )


async def test_stats_now_largest_quake(db_url):
    quakes = [
        quake("a", 1, 3.0),
        quake("b", 5, 5.5),
        quake("c", 20, 4.0),
        quake("old", 30, 8.0),
    ]
    await seed(db_url, quakes)
    app = make_app(db_url)
    for q in quakes:
        app.state.live.apply(q)
    with TestClient(app) as c:
        body = c.get("/api/stats/now").json()
    assert body["earthquakes_24h"] == 3
    assert body["largest_quake_24h"]["id"] == "b"
    assert body["largest_quake_24h"]["mag"] == pytest.approx(5.5)


async def test_status_separates_upstream_and_internal(db_url):
    await seed(
        db_url,
        fetches=[
            fetch("adsbfi", False, "upstream", 100), fetch("adsbfi", False, "upstream", 200),
            fetch("adsbfi", False, "internal", 300),
            fetch("adsbfi", True, "ok", 60, n=50, lag=4.0), fetch("adsbfi", True, "ok", 120, n=50, lag=2.0),
            fetch("adsbfi", False, "upstream", 3 * 86400),  # outside 24 h
            fetch("usgs", True, "ok", 30, n=10, lag=1.0),
        ],
    )  # fmt: skip
    app = make_app(db_url)
    with TestClient(app) as c:
        res = c.get("/api/status")
    assert res.status_code == 200
    body = res.json()
    feeds = {f["source"]: f for f in body["feeds"]}
    assert feeds["adsbfi"]["errors_24h"] == {"upstream": 2, "internal": 1}
    assert feeds["usgs"]["errors_24h"] == {"upstream": 0, "internal": 0}
    assert feeds["adsbfi"]["events_per_min"] == 10.0
    assert feeds["adsbfi"]["median_lag_s"] == pytest.approx(3.0)
    assert body["db_size_bytes"] > 0
    assert "secret detail" not in res.text


async def test_healthz_ok(db_url):
    with TestClient(make_app(db_url)) as c:
        res = c.get("/api/healthz")
    assert res.status_code == 200 and res.json() == {"ok": True}


def ship(age_s: float, lon: float, eid: str = "230111000", cat_type: int = 71) -> Event:
    t = NOW - timedelta(seconds=age_s)
    return Event(
        source="openwaters", kind="vessel", entity_id=eid, observed_at=t, received_at=t,
        lon=lon, lat=60.0, speed_ms=7.0, heading_deg=10.0,
        attrs={"name": "ARCTIC", "type": cat_type, "class": "A", "flag": "FI", "length": 180.0,
               "beam": 28.0, "nav_status": 0, "upstream": "terrestrial"},
    )  # fmt: skip


async def test_entity_vessel_with_6h_track(db_url):
    # out of order; 5 h is inside the 6 h window, 7 h is not
    await seed(
        db_url,
        [ship(60, 3.0), ship(5 * 3600, 1.0), ship(300, 2.0), ship(7 * 3600, 0.0)],
    )
    app = make_app(db_url)
    app.state.live.apply(ship(60, 3.0))
    with TestClient(app) as c:
        body = c.get("/api/entity/vessel/230111000").json()
        assert c.get("/api/entity/vessel/999").status_code == 404
    assert (
        body["id"] == "230111000"
        and body["name"] == "ARCTIC"
        and body["cat"] == "cargo"
    )
    assert [p[0] for p in body["track"]] == [1.0, 2.0, 3.0]
    assert body["attrs"] == {
        "type": 71, "class": "A", "length": 180.0, "beam": 28.0, "nav_status": 0,
        "upstream": "terrestrial",
    }  # fmt: skip


async def test_stats_now_vessels_by_category(db_url):
    app = make_app(db_url)
    for i, code in enumerate([70, 71, 80, 30, None]):
        e = ship(60, float(i), eid=str(i + 1), cat_type=code if code is not None else 0)
        if code is None:
            e.attrs.pop("type")
        app.state.live.apply(e)
    with TestClient(app) as c:
        body = c.get("/api/stats/now").json()
    assert body["vessels"] == {
        "total": 5,
        "by_cat": {"cargo": 2, "tanker": 1, "fishing": 1, "other": 1},
    }
    assert body["aircraft"] == 0


def fire(
    key: str, age_h: float, lon: float, lat: float, frp: float, sat: str = "N20"
) -> Event:
    t = NOW - timedelta(hours=age_h)
    return Event(
        source="firms", kind="fire", entity_id=key, observed_at=t, received_at=t,
        lon=lon, lat=lat,
        attrs={"frp": frp, "bright_ti4": 330.0, "confidence": "high", "satellite": sat,
               "daynight": "N"},
    )  # fmt: skip


async def test_entity_fire_cell_with_detections(db_url):
    fires = [
        fire("a", 1, 10.01, 20.01, 5.0),
        fire("b", 3, 10.03, 20.03, 30.0, sat="N21"),
        fire("c", 2, 10.04, 20.04, 7.0),
        fire("old", 30, 10.02, 20.02, 900.0),  # in the cell but older than 24 h
        fire("next", 1, 10.06, 20.01, 1.0),  # the neighbouring cell 200:101
    ]
    await seed(db_url, fires)
    app = make_app(db_url)
    for f in fires:
        if f.entity_id != "old":
            app.state.live.apply(f)
    with TestClient(app) as c:
        body = c.get("/api/entity/fire/200:100").json()
        assert c.get("/api/entity/fire/1:1").status_code == 404
        assert c.get("/api/entity/fire/nonsense").status_code == 404
    assert body["id"] == "200:100" and body["n"] == 3 and body["frp"] == 30.0
    dets = body["detections"]
    assert [d[3] for d in dets] == [5.0, 7.0, 30.0]  # newest first
    assert dets[0][:2] == [10.01, 20.01]
    assert dets[0][2] == pytest.approx((NOW - timedelta(hours=1)).timestamp())
    assert dets[0][4:] == ["N20", "high"] and dets[2][4] == "N21"


async def test_stats_now_fires(db_url):
    app = make_app(db_url)
    for f in [
        fire("a", 1, 2.351, 48.851, 5.0), fire("b", 1, 2.352, 48.852, 5.0),  # one cell, Europe
        fire("c", 1, 179.0, 30.0, 1.0),  # mid North Pacific: in no region
        fire("d", 1, -60.0, -10.0, 1.0),  # Amazon
    ]:  # fmt: skip
        app.state.live.apply(f)
    with TestClient(app) as c:
        body = c.get("/api/stats/now").json()
    assert body["fires"]["cells"] == 3
    assert body["fires"]["detections_24h"] == 4
    by = body["fires"]["by_region"]
    assert by["Europe"] == 1 and by["South America"] == 1 and by["Other"] == 1
    assert sum(by.values()) == 3


def storm(eid: str, ended: bool = False) -> Event:
    attrs = {
        "name": "CHAMPI-26", "alert": "Red", "wind_kmh": 296.3, "category": "Typhoon",
        "countries": ["Japan"], "url": "u", "episode": 46, "updated": NOW.isoformat(),
        "past": [[127.4, 31.2, NOW.timestamp(), None]], "forecast": [], "cone": None,
    }  # fmt: skip
    if ended:
        attrs["ended"] = True
    return Event(
        source="gdacs", kind="storm", entity_id=eid, observed_at=NOW, received_at=NOW,
        lon=127.4, lat=31.2, attrs=attrs,
    )  # fmt: skip


async def test_entity_storm_from_storage(db_url):
    await seed(db_url, [storm("1001338"), storm("1001338", ended=True)])
    app = make_app(db_url)
    with TestClient(app) as c:
        body = c.get("/api/entity/storm/1001338").json()
        assert c.get("/api/entity/storm/nope").status_code == 404
        assert c.get("/api/storms/active").json() == []  # nothing live
    assert body["id"] == "1001338" and body["ended"] is True
    assert body["past"] == [[127.4, 31.2, NOW.timestamp(), None]]
