"""Seeding from Postgres. The integration test needs the dev stack (DB on DATABASE_URL)."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio

from api.live_state import LiveState
from api.seed import seed_live_state
from shared.events import Event
from writer.migrate import migrate
from writer.store import store_events

NOW = datetime.now(UTC).replace(microsecond=0)
ADMIN_URL = os.environ.get(
    "DATABASE_URL", "postgresql://living:living@localhost:5432/living"
)


async def test_seed_unreachable_postgres_starts_empty():
    live = LiveState()
    out = await seed_live_state("postgresql://nobody:x@127.0.0.1:1/none", live)
    zero = {"aircraft": 0, "earthquake": 0, "vessel": 0, "fire": 0, "storm": 0}
    assert out == zero
    assert live.counts() == zero


@pytest_asyncio.fixture
async def db_url():
    name = f"living_test_{uuid.uuid4().hex[:8]}"
    admin = await asyncpg.connect(ADMIN_URL)
    await admin.execute(f'CREATE DATABASE "{name}"')
    c = await asyncpg.connect(ADMIN_URL.rsplit("/", 1)[0] + "/" + name)
    await migrate(c)
    await c.close()
    try:
        yield ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    finally:
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        await admin.close()


def plane(eid: str, age_s: float, lon: float) -> Event:
    t = NOW - timedelta(seconds=age_s)
    return Event(
        source="adsbfi", kind="aircraft", entity_id=eid, observed_at=t, received_at=t,
        lon=lon, lat=40.0, alt_m=1000.0, speed_ms=100.0, heading_deg=45.0,
        attrs={"callsign": f"C{eid}", "on_ground": False},
    )  # fmt: skip


def quake(eid: str, age_h: float, mag: float, updated: datetime | None = None) -> Event:
    t = NOW - timedelta(hours=age_h)
    return Event(
        source="usgs", kind="earthquake", entity_id=eid, observed_at=t, received_at=t,
        lon=-120.0, lat=35.0,
        attrs={"mag": mag, "place": "Somewhere", "depth_km": 8.0, "url": "u", "magType": "ml",
               "updated": (updated or t).isoformat()},
    )  # fmt: skip


@pytest.mark.integration
async def test_seed_latest_row_per_aircraft_and_recent_quakes(db_url):
    c = await asyncpg.connect(db_url)
    await store_events(
        c,
        [
            plane("old1", 600, 1.0), plane("old1", 60, 2.0),  # two rows: latest wins
            plane("stale", 1000, 3.0),  # outside 15 min
            plane("ok2", 120, 4.0),
            quake("q_recent", 2, 4.1), quake("q_old", 30, 5.0),
        ],
    )  # fmt: skip
    await store_events(c, [quake("q_recent", 2, 4.6, updated=NOW)])  # revised in place
    await c.close()

    live = LiveState()
    out = await seed_live_state(db_url, live, now=NOW)
    assert out == {"aircraft": 2, "earthquake": 1, "vessel": 0, "fire": 0, "storm": 0}

    snap = live.snapshot({"aircraft", "earthquake"})["layers"]
    ac = {r[0]: r for r in snap["aircraft"]["rows"]}
    assert set(ac) == {"old1", "ok2"}
    assert ac["old1"][1] == 2.0 and ac["old1"][7] == "Cold1" and ac["old1"][8] is False
    assert [r[0] for r in snap["earthquake"]["rows"]] == ["q_recent"]
    assert snap["earthquake"]["rows"][0][3] == pytest.approx(4.6)


def ship(eid: str, age_s: float, lon: float) -> Event:
    t = NOW - timedelta(seconds=age_s)
    return Event(
        source="openwaters", kind="vessel", entity_id=eid, observed_at=t, received_at=t,
        lon=lon, lat=10.0, speed_ms=5.0, heading_deg=90.0,
        attrs={"name": f"S{eid}", "type": 80, "flag": "NO"},
    )  # fmt: skip


@pytest.mark.integration
async def test_seed_loads_recent_vessels(db_url):
    c = await asyncpg.connect(db_url)
    await store_events(
        c,
        [
            ship("1", 1500, 1.0),
            ship("1", 600, 2.0),
            ship("2", 1900, 3.0),
            ship("3", 60, 4.0),
        ],
    )
    await c.close()
    live = LiveState()
    out = await seed_live_state(db_url, live, now=NOW)
    assert out["vessel"] == 2
    rows = {r[0]: r for r in live.snapshot({"vessel"})["layers"]["vessel"]["rows"]}
    assert set(rows) == {"1", "3"}  # "2" is older than 30 min
    assert rows["1"][1] == 2.0 and rows["1"][6] == "S1" and rows["1"][7] == "tanker"


def fire(key: str, age_h: float, lon: float, lat: float, frp: float) -> Event:
    t = NOW - timedelta(hours=age_h)
    return Event(
        source="firms", kind="fire", entity_id=key, observed_at=t, received_at=t,
        lon=lon, lat=lat,
        attrs={"frp": frp, "bright_ti4": 330.0, "confidence": "nominal", "satellite": "N20",
               "daynight": "D"},
    )  # fmt: skip


@pytest.mark.integration
async def test_seed_rebuilds_fire_cells_from_last_24h(db_url):
    c = await asyncpg.connect(db_url)
    await store_events(
        c,
        [
            fire("a", 1, 10.01, 20.01, 5.0),
            fire("b", 3, 10.03, 20.03, 30.0),
            fire("old", 30, 10.02, 20.02, 900.0),  # outside 24 h
            fire("c", 2, -60.0, -10.0, 2.0),
        ],
    )
    await c.close()
    live = LiveState()
    out = await seed_live_state(db_url, live, now=NOW)
    assert out["fire"] == 3
    cells = {r[0]: r for r in live.snapshot({"fire"})["layers"]["fire"]["rows"]}
    assert set(cells) == {"200:100", "-100:-600"}
    assert cells["200:100"][1:5] == [10.02, 20.02, 30.0, 2]
    assert cells["200:100"][5] == (NOW - timedelta(hours=1)).timestamp()


def storm(eid: str, updated_age_h: float, ended: bool = False) -> Event:
    updated = NOW - timedelta(hours=updated_age_h)
    t = updated - timedelta(hours=3)
    attrs = {
        "name": f"S{eid}", "alert": "Green", "wind_kmh": 90.0, "category": "TS",
        "countries": [], "url": "u", "episode": 1, "updated": updated.isoformat(),
        "past": [[150.0, 15.0, t.timestamp(), None]], "forecast": [], "cone": None,
    }  # fmt: skip
    if ended:
        attrs["ended"] = True
    return Event(
        source="gdacs", kind="storm", entity_id=eid, observed_at=t, received_at=updated,
        lon=150.0, lat=15.0, attrs=attrs,
    )  # fmt: skip


@pytest.mark.integration
async def test_seed_loads_live_storms(db_url):
    c = await asyncpg.connect(db_url)
    await store_events(
        c, [storm("a", 1), storm("old", 10), storm("done", 1, ended=True)]
    )
    await c.close()
    live = LiveState()
    out = await seed_live_state(db_url, live, now=NOW)
    assert out["storm"] == 1
    assert [r[0] for r in live.snapshot({"storm"})["layers"]["storm"]["rows"]] == ["a"]
    assert live.storm("a")["past"] == [
        [150.0, 15.0, (NOW - timedelta(hours=4)).timestamp(), None]
    ]
