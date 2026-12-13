"""Replay endpoints against the dev Postgres (seeded rows in a throwaway database)."""

from __future__ import annotations

import os
import time
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio
from starlette.testclient import TestClient

from api.fire_cells import cell_id
from api.live_state import AIRCRAFT_TTL_S, FIELDS, STORM_TTL_S, VESSEL_TTL_S
from api.main import create_app
from shared.events import Event
from writer.migrate import migrate
from writer.store import store_events

pytestmark = pytest.mark.integration

ADMIN_URL = os.environ.get(
    "DATABASE_URL", "postgresql://living:living@localhost:5432/living"
)
REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")

# An hour boundary 3-4 h ago, so the 120 s buckets line up with the test's times.
B = datetime.fromtimestamp((int(time.time()) // 3600 - 3) * 3600, UTC)
BS = B.timestamp()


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


async def seed(db_url: str, events: list[Event]) -> None:
    c = await asyncpg.connect(db_url)
    try:
        await store_events(c, events)
    finally:
        await c.close()


def client(db_url: str) -> TestClient:
    app = create_app(tail=False, seed=False, database_url=db_url, redis_url=REDIS_URL)
    return TestClient(app)


def at(dt_s: float) -> datetime:
    return B + timedelta(seconds=dt_s)


def plane(eid: str, dt_s: float, lon: float = 1.0) -> Event:
    t = at(dt_s)
    return Event(
        source="adsbfi", kind="aircraft", entity_id=eid, observed_at=t, received_at=t,
        lon=lon, lat=40.0, alt_m=1000.0, speed_ms=100.0, heading_deg=45.0,
        attrs={"callsign": f"CS{eid}", "on_ground": False, "squawk": "1234"},
    )  # fmt: skip


def ship(eid: str, dt_s: float, lon: float = 3.0) -> Event:
    t = at(dt_s)
    return Event(
        source="openwaters", kind="vessel", entity_id=eid, observed_at=t, received_at=t,
        lon=lon, lat=60.0, speed_ms=7.0, heading_deg=10.0,
        attrs={"name": "ARCTIC", "type": 71, "class": "A", "flag": "FI", "length": 180.0},
    )  # fmt: skip


def storm(eid: str, dt_s: float, lon: float = 127.4) -> Event:
    t = at(dt_s)
    return Event(
        source="gdacs", kind="storm", entity_id=eid, observed_at=t, received_at=t,
        lon=lon, lat=31.2,
        attrs={"name": "CHAMPI-26", "alert": "Red", "wind_kmh": 296.3, "updated": t.isoformat(),
               "past": [], "forecast": [], "cone": None},
    )  # fmt: skip


def quake(eid: str, dt_s: float) -> Event:
    t = at(dt_s)
    return Event(
        source="usgs", kind="earthquake", entity_id=eid, observed_at=t, received_at=t,
        lon=-120.0, lat=35.0,
        attrs={"mag": 4.5, "place": f"near {eid}", "depth_km": 8.0, "url": "u", "magType": "ml",
               "updated": t.isoformat()},
    )  # fmt: skip


def fire(key: str, dt_s: float, lon: float, lat: float, frp: float) -> Event:
    t = at(dt_s)
    return Event(
        source="firms", kind="fire", entity_id=key, observed_at=t, received_at=t,
        lon=lon, lat=lat,
        attrs={"frp": frp, "bright_ti4": 330.0, "confidence": "high", "satellite": "N20",
               "daynight": "N"},
    )  # fmt: skip


def positions(c: TestClient, kind: str, frm: float, to: float):
    return c.get("/api/replay/positions", params={"kind": kind, "from": frm, "to": to})


async def test_positions_window_limits(db_url):
    now = datetime.now(UTC).timestamp()
    with client(db_url) as c:
        assert positions(c, "aircraft", BS, BS + 900).status_code == 200
        assert positions(c, "aircraft", BS, BS + 901).status_code == 400  # > 15 min
        assert positions(c, "aircraft", BS, BS - 1).status_code == 400  # backwards
        old = now - 24 * 3600 - 60
        assert positions(c, "aircraft", old, old + 60).status_code == 400  # > 24 h ago
        assert positions(c, "earthquake", BS, BS + 60).status_code == 400  # not a mover
        assert positions(c, "boats", BS, BS + 60).status_code == 400
        assert positions(c, "aircraft", "nan", BS).status_code == 400
        res = c.get("/api/replay/positions", params={"kind": "aircraft", "from": BS})
        assert res.status_code == 422  # `to` missing


async def test_positions_aircraft_thinned_to_one_per_120s(db_url):
    # Plane "a" reports every 10 s for 5 min; "b" twice inside one bucket.
    events = [plane("a", s, lon=s / 100) for s in range(0, 300, 10)]
    events += [plane("b", 65), plane("b", 70)]
    await seed(db_url, events)
    with client(db_url) as c:
        body = positions(c, "aircraft", BS, BS + 900).json()
    assert body["kind"] == "aircraft" and body["fields"] == FIELDS["aircraft"]
    assert body["from"] == BS and body["to"] == BS + 900
    rows = [dict(zip(body["fields"], r, strict=True)) for r in body["rows"]]
    # Newest in each 120 s bucket, in time order across entities.
    assert [(r["id"], r["t"] - BS) for r in rows] == [
        ("b", 70), ("a", 110), ("a", 230), ("a", 290),
    ]  # fmt: skip
    assert rows[1] == {
        "id": "a", "lon": 1.1, "lat": 40.0, "alt_m": 1000.0, "speed_ms": 100.0,
        "heading_deg": 45.0, "t": BS + 110, "callsign": "CSa", "on_ground": False,
    }  # fmt: skip


async def test_positions_window_is_half_open_and_kind_filtered(db_url):
    await seed(
        db_url,
        [
            ship("230111000", 0), ship("230111000", 300), ship("230111000", 600),
            ship("230222000", 150), plane("a", 100), storm("1001338", 200),
        ],
    )  # fmt: skip
    with client(db_url) as c:
        ships = positions(c, "vessel", BS, BS + 600).json()
        storms = positions(c, "storm", BS, BS + 600).json()
        later = positions(c, "vessel", BS + 600, BS + 900).json()
    assert ships["fields"] == FIELDS["vessel"]
    # [from, to): the 600 s fix belongs to the next slice, not this one.
    assert [(r[0], r[5] - BS) for r in ships["rows"]] == [
        ("230111000", 0), ("230222000", 150), ("230111000", 300),
    ]  # fmt: skip
    assert ships["rows"][0][6:] == ["ARCTIC", "cargo", "FI"]  # name, cat, flag
    assert [(r[0], r[5] - BS) for r in later["rows"]] == [("230111000", 600)]
    assert storms["fields"] == FIELDS["storm"]
    assert storms["rows"] == [
        ["1001338", 127.4, 31.2, 296.3, BS + 200, "CHAMPI-26", "Red"]
    ]


async def test_state_at_time_respects_ttls_and_24h_windows(db_url):
    T = 2 * 3600.0  # the instant asked for, relative to B
    await seed(
        db_url,
        [
            # aircraft: latest per entity within AIRCRAFT_TTL_S before T
            plane("a", T - 600, lon=1.0), plane("a", T - 100, lon=2.0),
            plane("a", T + 30, lon=9.0),  # after T: not yet seen
            plane("gone", T - AIRCRAFT_TTL_S - 10),
            # vessels: VESSEL_TTL_S
            ship("in", T - VESSEL_TTL_S + 60), ship("out", T - VESSEL_TTL_S - 60),
            # storms: STORM_TTL_S
            storm("s_in", T - STORM_TTL_S + 600), storm("s_out", T - STORM_TTL_S - 600),
            # quakes: 24 h before T
            quake("q_in", T - 23 * 3600), quake("q_out", T - 25 * 3600), quake("q_future", T + 60),
            # fires: two in one 0.1° cell, one in another, one too old, one after T
            fire("f1", T - 3600, 10.01, 20.01, 5.0), fire("f2", T - 7200, 10.03, 20.03, 30.0),
            fire("f3", T - 60, 10.06, 20.01, 1.0), fire("f_old", T - 25 * 3600, 10.02, 20.02, 900.0),
            fire("f_future", T + 60, 10.02, 20.02, 700.0),
        ],
    )  # fmt: skip
    with client(db_url) as c:
        res = c.get("/api/replay/state", params={"at": BS + T})
    assert res.status_code == 200
    body = res.json()
    assert body["at"] == BS + T
    layers = body["layers"]
    assert set(layers) == set(FIELDS)
    for kind, layer in layers.items():
        assert layer["fields"] == FIELDS[kind]

    def by_id(kind: str) -> dict[str, dict]:
        return {
            r[0]: dict(zip(FIELDS[kind], r, strict=True)) for r in layers[kind]["rows"]
        }

    planes = by_id("aircraft")
    assert set(planes) == {"a"} and planes["a"]["lon"] == 2.0
    assert planes["a"]["t"] == BS + T - 100
    assert set(by_id("vessel")) == {"in"} and by_id("vessel")["in"]["cat"] == "cargo"
    assert set(by_id("storm")) == {"s_in"}
    assert set(by_id("earthquake")) == {"q_in"}
    assert by_id("earthquake")["q_in"]["mag"] == 4.5
    fires = by_id("fire")
    assert set(fires) == {cell_id(20.01, 10.01), cell_id(20.01, 10.06)}
    cell = fires["200:100"]
    assert cell["n"] == 2 and cell["frp"] == 30.0
    assert cell["lon"] == 10.02 and cell["lat"] == 20.02  # centroid
    assert cell["t"] == BS + T - 3600 and cell["t0"] == BS + T - 7200
    assert fires["200:101"]["n"] == 1


async def test_state_rejects_instants_older_than_24h(db_url):
    now = datetime.now(UTC).timestamp()
    with client(db_url) as c:
        assert (
            c.get("/api/replay/state", params={"at": now - 25 * 3600}).status_code
            == 400
        )
        assert c.get("/api/replay/state", params={"at": "inf"}).status_code == 400
        assert c.get("/api/replay/state", params={"at": now}).status_code == 200


async def test_state_kinds_filters_layers(db_url):
    T = 2 * 3600.0
    await seed(
        db_url,
        [plane("a", T - 100), ship("v", T - 100), quake("q", T - 600),
         fire("f", T - 600, 10.01, 20.01, 5.0)],
    )  # fmt: skip
    with client(db_url) as c:
        res = c.get(
            "/api/replay/state", params={"at": BS + T, "kinds": "earthquake,fire"}
        )
        assert res.status_code == 200
        layers = res.json()["layers"]
        assert set(layers) == {"earthquake", "fire"}
        assert [r[0] for r in layers["earthquake"]["rows"]] == ["q"]
        assert len(layers["fire"]["rows"]) == 1
        # Default: every kind.
        full = c.get("/api/replay/state", params={"at": BS + T}).json()["layers"]
        assert set(full) == set(FIELDS)
        assert [r[0] for r in full["aircraft"]["rows"]] == ["a"]


async def test_state_rejects_unknown_kinds(db_url):
    with client(db_url) as c:
        for bad in ("plane", "earthquake,nope", ""):
            res = c.get("/api/replay/state", params={"at": BS, "kinds": bad})
            assert res.status_code == 400, bad
