"""Writer integration tests. Need `docker compose -f infra/docker-compose.dev.yml up -d`."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio
import redis.asyncio as aioredis

import writer.main as writer_main
from shared.events import Event
from shared.streams import FETCH_STREAM, FetchRecord, publish, stream_key
from writer.main import GROUP, Writer
from writer.migrate import migrate
from writer.store import store_events, store_fetches

pytestmark = pytest.mark.integration

ADMIN_URL = os.environ.get(
    "DATABASE_URL", "postgresql://living:living@localhost:5432/living"
)
# Tests flush this Redis db, so it is never the dev default (db 0).
TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
T0 = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


@pytest_asyncio.fixture
async def db_url():
    """A fresh database per test, dropped afterwards."""
    name = f"living_test_{uuid.uuid4().hex[:8]}"
    admin = await asyncpg.connect(ADMIN_URL)
    await admin.execute(f'CREATE DATABASE "{name}"')
    try:
        yield ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    finally:
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        await admin.close()


@pytest_asyncio.fixture
async def conn(db_url):
    c = await asyncpg.connect(db_url)
    await migrate(c)
    yield c
    await c.close()


@pytest_asyncio.fixture
async def pool(db_url, conn):  # conn ensures the schema exists
    p = await asyncpg.create_pool(db_url, min_size=1, max_size=3)
    yield p
    await p.close()


@pytest_asyncio.fixture
async def redis():
    r = aioredis.from_url(TEST_REDIS_URL)
    await r.flushdb()
    yield r
    await r.flushdb()
    await r.aclose()


def plane(i: int, lon: float = 10.0, lat: float = 50.0) -> Event:
    return Event(
        source="adsbfi", kind="aircraft", entity_id=f"abc{i:03d}",
        observed_at=T0 + timedelta(seconds=i), received_at=T0 + timedelta(seconds=i + 1),
        lon=lon + i, lat=lat - i, alt_m=10000.0, speed_ms=200.0, heading_deg=90.0,
        attrs={"callsign": f"TST{i}"},
    )  # fmt: skip


def quake(mag: float, updated: datetime, eid: str = "us7000test") -> Event:
    return Event(
        source="usgs", kind="earthquake", entity_id=eid, observed_at=T0, received_at=T0,
        lon=-120.5, lat=35.25,
        attrs={"mag": mag, "place": "Somewhere", "depth_km": 8.0, "url": "http://x",
               "updated": updated.isoformat(), "magType": "ml"},
    )  # fmt: skip


async def test_migrate_idempotent(db_url):
    c = await asyncpg.connect(db_url)
    try:
        assert await migrate(c) == [
            "001_init", "002_fires", "003_storms", "004_replay", "005_anomalies",
        ]  # fmt: skip
        assert await migrate(c) == []
    finally:
        await c.close()


async def test_store_aircraft_rows(conn):
    await store_events(conn, [plane(0), plane(1), plane(2)])
    rows = await conn.fetch(
        "SELECT entity_id, ST_X(geom::geometry) AS x, ST_Y(geom::geometry) AS y, attrs "
        "FROM positions ORDER BY entity_id"
    )
    assert [(r["entity_id"], r["x"], r["y"]) for r in rows] == [
        ("abc000", 10.0, 50.0), ("abc001", 11.0, 49.0), ("abc002", 12.0, 48.0),
    ]  # fmt: skip
    assert rows[0]["attrs"] == '{"callsign": "TST0"}'


async def test_earthquake_upsert_updates_in_place(conn):
    await store_events(conn, [quake(4.1, T0)])
    await store_events(conn, [quake(4.6, T0 + timedelta(minutes=5))])
    rows = await conn.fetch("SELECT mag, mag_type, updated_at FROM earthquakes")
    assert len(rows) == 1
    assert rows[0]["mag"] == pytest.approx(4.6)
    assert rows[0]["updated_at"] == T0 + timedelta(minutes=5)


async def test_earthquake_older_update_ignored(conn):
    await store_events(conn, [quake(4.6, T0 + timedelta(minutes=5))])
    await store_events(conn, [quake(4.1, T0)])
    rows = await conn.fetch("SELECT mag FROM earthquakes")
    assert len(rows) == 1 and rows[0]["mag"] == pytest.approx(4.6)


async def test_store_fetches(conn):
    rec = FetchRecord("adsbfi", T0, False, "upstream", "HTTP 503", 0, 120, None)
    await store_fetches(conn, [rec])
    row = await conn.fetchrow("SELECT * FROM fetches")
    assert (row["source"], row["ok"], row["cause"], row["lag_s"]) == (
        "adsbfi",
        False,
        "upstream",
        None,
    )


async def test_writer_acks_after_commit(redis, pool):
    await publish(redis, [plane(i) for i in range(10)])
    w = Writer(redis, pool)
    await w.ensure_groups()
    assert await w.run_once(block_ms=200) == 10
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT count(*) FROM positions") == 10
    assert (await redis.xpending(stream_key("aircraft"), GROUP))["pending"] == 0


async def test_writer_recovers_pending(redis, pool):
    await publish(redis, [plane(i) for i in range(10)])
    w = Writer(redis, pool)
    await w.ensure_groups()
    # Simulated crash: entries delivered to the consumer but never acked or stored.
    await redis.xreadgroup(GROUP, w.consumer, {stream_key("aircraft"): ">"}, count=100)
    assert (await redis.xpending(stream_key("aircraft"), GROUP))["pending"] == 10

    restarted = Writer(redis, pool)
    await restarted.ensure_groups()
    assert await restarted.recover() == 10
    assert await restarted.run_once(block_ms=100) == 0
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT count(*) FROM positions") == 10
    assert (await redis.xpending(stream_key("aircraft"), GROUP))["pending"] == 0


async def test_writer_leaves_entries_pending_when_db_fails(redis, pool):
    await publish(redis, [plane(0)])
    w = Writer(redis, pool)
    await w.ensure_groups()
    async with pool.acquire() as c:
        await c.execute("ALTER TABLE positions RENAME TO positions_gone")
    with pytest.raises(asyncpg.PostgresError):
        await w.run_once(block_ms=200)
    assert (await redis.xpending(stream_key("aircraft"), GROUP))["pending"] == 1
    async with pool.acquire() as c:
        await c.execute("ALTER TABLE positions_gone RENAME TO positions")
    assert await w.recover() == 1
    assert (await redis.xpending(stream_key("aircraft"), GROUP))["pending"] == 0


async def test_malformed_entry_is_acked_and_does_not_block(redis, pool):
    key = stream_key("aircraft")
    await redis.xadd(key, {"garbage": "1"})  # missing fields
    bad_pos = plane(1).to_fields() | {"lat": "999.0"}
    await redis.xadd(key, bad_pos)
    await publish(redis, [plane(2), plane(3)])
    await redis.xadd(FETCH_STREAM, {"source": "adsbfi"})  # malformed fetch record
    await redis.xadd(
        FETCH_STREAM, FetchRecord("usgs", T0, True, "ok", "", 5, 80, 1.5).to_fields()
    )

    w = Writer(redis, pool)
    await w.ensure_groups()
    assert await w.run_once(block_ms=200) == 6
    async with pool.acquire() as c:
        ids = [
            r[0] for r in await c.fetch("SELECT entity_id FROM positions ORDER BY 1")
        ]
        assert ids == ["abc002", "abc003"]
        assert await c.fetchval("SELECT count(*) FROM fetches") == 1
    for k in (key, FETCH_STREAM):
        assert (await redis.xpending(k, GROUP))["pending"] == 0


async def test_nul_byte_in_attrs_is_stripped_and_stored(redis, pool):
    e = plane(1)
    e = replace(e, entity_id="zz\x00c1", attrs={"callsign": "AB\x00C", "n": ["x\x00y"]})
    await publish(redis, [e, plane(2)])
    w = Writer(redis, pool)
    await w.ensure_groups()
    assert await w.run_once(block_ms=200) == 2
    async with pool.acquire() as c:
        rows = await c.fetch("SELECT entity_id, attrs FROM positions ORDER BY 1 DESC")
    assert rows[0]["entity_id"] == "zzc1"
    assert json.loads(rows[0]["attrs"]) == {"callsign": "ABC", "n": ["xy"]}
    assert len(rows) == 2
    assert (await redis.xpending(stream_key("aircraft"), GROUP))["pending"] == 0


async def test_bad_earthquake_fields_are_dropped_at_parse(redis, pool):
    key = stream_key("earthquake")
    base = quake(4.0, T0, "good").to_fields()
    for bad in (
        {"updated": "not-a-date", "mag": 1},
        {"updated": "2026-12-12T12:00:00", "mag": 1},  # naive
        {"updated": T0.isoformat(), "mag": "big"},
    ):
        attrs = json.loads(base["attrs"]) | bad
        await redis.xadd(key, base | {"entity_id": "bad", "attrs": json.dumps(attrs)})
    await redis.xadd(key, base | {"attrs": "[1, 2]"})  # valid JSON, not an object
    await redis.xadd(key, base)
    w = Writer(redis, pool)
    await w.ensure_groups()
    assert await w.run_once(block_ms=200) == 5
    async with pool.acquire() as c:
        assert [r[0] for r in await c.fetch("SELECT id FROM earthquakes")] == ["good"]
    assert (await redis.xpending(key, GROUP))["pending"] == 0


async def test_data_error_on_one_entry_is_isolated(redis, pool, monkeypatch):
    real = writer_main.store_events

    async def flaky(conn, events):
        if any(e.entity_id == "abc002" for e in events):
            raise asyncpg.DataError("forced")
        await real(conn, events)

    monkeypatch.setattr(writer_main, "store_events", flaky)
    await publish(redis, [plane(i) for i in range(5)])
    w = Writer(redis, pool)
    await w.ensure_groups()
    assert await w.run_once(block_ms=200) == 5
    async with pool.acquire() as c:
        ids = [
            r[0] for r in await c.fetch("SELECT entity_id FROM positions ORDER BY 1")
        ]
    assert ids == ["abc000", "abc001", "abc003", "abc004"]
    assert (await redis.xpending(stream_key("aircraft"), GROUP))["pending"] == 0


async def test_writer_resumes_after_group_loss(redis, pool):
    stop = asyncio.Event()
    w = Writer(redis, pool)
    task = asyncio.create_task(w.run(stop))
    try:
        await publish(redis, [plane(0)])
        await _wait_rows(pool, 1)
        await redis.flushdb()  # simulates Redis restarting without persistence
        await publish(redis, [plane(1)])
        await _wait_rows(pool, 2)
    finally:
        stop.set()
        await asyncio.wait_for(task, 10)


async def _wait_rows(pool, n, timeout=10.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        async with pool.acquire() as c:
            if await c.fetchval("SELECT count(*) FROM positions") >= n:
                return
        await asyncio.sleep(0.1)
    raise AssertionError(f"expected {n} rows")


def ship(i: int) -> Event:
    return Event(
        source="openwaters", kind="vessel", entity_id=f"2301110{i:02d}",
        observed_at=T0 + timedelta(seconds=i), received_at=T0 + timedelta(seconds=i + 1),
        lon=4.0 + i, lat=51.0, speed_ms=6.0, heading_deg=270.0,
        attrs={"name": f"S{i}", "type": 70},
    )  # fmt: skip


async def test_store_vessel_rows(conn):
    await store_events(conn, [ship(0), ship(1), plane(0)])
    rows = await conn.fetch(
        "SELECT kind, source, entity_id, speed_ms, heading_deg, attrs FROM positions "
        "WHERE kind = 'vessel' ORDER BY entity_id"
    )
    assert [(r["source"], r["entity_id"]) for r in rows] == [
        ("openwaters", "230111000"), ("openwaters", "230111001"),
    ]  # fmt: skip
    assert (
        rows[0]["speed_ms"] == pytest.approx(6.0)
        and rows[0]["attrs"] == '{"name": "S0", "type": 70}'
    )


async def test_writer_stores_vessels_from_stream(redis, pool):
    await publish(redis, [ship(0), ship(1)])
    w = Writer(redis, pool)
    await w.ensure_groups()
    assert await w.run_once(block_ms=200) == 2
    async with pool.acquire() as c:
        n = await c.fetchval("SELECT count(*) FROM positions WHERE kind = 'vessel'")
    assert n == 2
    assert (await redis.xpending(stream_key("vessel"), GROUP))["pending"] == 0


def fire(i: int, frp: float | None = 5.0) -> Event:
    t = T0 + timedelta(minutes=i)
    return Event(
        source="firms", kind="fire", entity_id=f"N21|2026-12-12{i:04d}|19.40000|-155.28000",
        observed_at=t, received_at=T0 + timedelta(hours=3), lon=-155.28, lat=19.4,
        attrs={"frp": frp, "bright_ti4": 331.5, "confidence": "nominal", "satellite": "N21",
               "daynight": "D"},
    )  # fmt: skip


async def test_fire_table_is_a_hypertable_with_retention(conn):
    assert (
        await conn.fetchval(
            "SELECT count(*) FROM timescaledb_information.hypertables "
            "WHERE hypertable_name = 'fire_detections'"
        )
        == 1
    )
    jobs = {
        r["proc_name"]
        for r in await conn.fetch(
            "SELECT proc_name FROM timescaledb_information.jobs "
            "WHERE hypertable_name = 'fire_detections'"
        )
    }
    assert {"policy_retention", "policy_compression"} <= jobs


async def test_store_fire_detections_ignores_duplicates(conn):
    await store_events(conn, [fire(0), fire(1, frp=None), fire(0)])  # dup in one batch
    await store_events(conn, [fire(1), fire(2)])  # dup across batches
    rows = await conn.fetch(
        "SELECT key, observed_at, received_at, ST_X(geom::geometry) AS x, "
        "ST_Y(geom::geometry) AS y, frp, bright_ti4, confidence, satellite, daynight "
        "FROM fire_detections ORDER BY observed_at"
    )
    assert [r["key"] for r in rows] == [fire(i).entity_id for i in range(3)]
    r = rows[0]
    assert (r["x"], r["y"]) == (-155.28, 19.4)
    assert r["observed_at"] == T0 and r["received_at"] == T0 + timedelta(hours=3)
    assert r["frp"] == pytest.approx(5.0) and r["bright_ti4"] == pytest.approx(331.5)
    assert (r["confidence"], r["satellite"], r["daynight"]) == ("nominal", "N21", "D")
    assert rows[1]["frp"] is None
    assert await conn.fetchval("SELECT count(*) FROM positions") == 0


async def test_writer_stores_fires_from_stream_and_drops_bad_ones(redis, pool):
    key = stream_key("fire")
    await publish(redis, [fire(0), fire(1)])
    bad = fire(2).to_fields()
    await redis.xadd(key, bad | {"attrs": json.dumps({"frp": "hot"})})
    await publish(redis, [fire(0)])  # re-delivered detection
    w = Writer(redis, pool)
    await w.ensure_groups()
    assert await w.run_once(block_ms=200) == 4
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT count(*) FROM fire_detections") == 2
    assert (await redis.xpending(key, GROUP))["pending"] == 0


def storm(
    t: datetime, updated: datetime, wind: float = 100.0, ended: bool = False
) -> Event:
    attrs = {
        "name": "CHAMPI-26", "alert": "Orange", "wind_kmh": wind, "category": "Typhoon",
        "countries": ["Japan"], "url": "u", "episode": 46, "updated": updated.isoformat(),
        "past": [[127.4, 31.2, t.timestamp(), None]], "forecast": [], "cone": None,
    }  # fmt: skip
    if ended:
        attrs["ended"] = True
    return Event(
        source="gdacs", kind="storm", entity_id="1001338", observed_at=t, received_at=updated,
        lon=127.4, lat=31.2, attrs=attrs,
    )  # fmt: skip


async def test_storms_upsert_latest_and_positions_for_replay(conn):
    t1, t2 = T0, T0 + timedelta(hours=6)
    await store_events(conn, [storm(t1, t1 + timedelta(hours=3), wind=100.0)])
    await store_events(conn, [storm(t2, t2 + timedelta(hours=3), wind=150.0)])
    await store_events(conn, [storm(t1, t1 + timedelta(hours=3), wind=50.0)])  # stale
    rows = await conn.fetch("SELECT id, name, updated_at, data FROM storms")
    assert len(rows) == 1
    r = rows[0]
    assert (r["id"], r["name"]) == ("1001338", "CHAMPI-26")
    assert r["updated_at"] == t2 + timedelta(hours=3)
    data = json.loads(r["data"])
    assert data["wind_kmh"] == 150.0 and data["t"] == t2.timestamp()
    assert data["id"] == "1001338" and data["lon"] == 127.4 and data["past"]
    pos = await conn.fetch(
        "SELECT entity_id, source, observed_at, attrs FROM positions "
        "WHERE kind = 'storm' ORDER BY observed_at"
    )
    assert [p["observed_at"] for p in pos] == [t1, t1, t2]  # every fix, for replay
    # Replay needs the marker, not the tracks: the position rows stay small.
    assert json.loads(pos[2]["attrs"]) == {
        "name": "CHAMPI-26",
        "alert": "Orange",
        "wind_kmh": 150.0,
    }


async def test_ended_storm_is_marked_and_adds_no_position(conn):
    await store_events(conn, [storm(T0, T0 + timedelta(hours=3))])
    await store_events(conn, [storm(T0, T0 + timedelta(hours=9), ended=True)])
    data = json.loads(await conn.fetchval("SELECT data FROM storms"))
    assert data["ended"] is True
    n = await conn.fetchval("SELECT count(*) FROM positions WHERE kind = 'storm'")
    assert n == 1


async def test_writer_stores_storms_from_stream(redis, pool):
    await publish(redis, [storm(T0, T0 + timedelta(hours=3))])
    w = Writer(redis, pool)
    await w.ensure_groups()
    assert await w.run_once(block_ms=200) == 1
    async with pool.acquire() as c:
        assert await c.fetchval("SELECT count(*) FROM storms") == 1
    assert (await redis.xpending(stream_key("storm"), GROUP))["pending"] == 0


async def test_storm_record_at_the_ended_update_replaces_the_ended_row(conn):
    d = T0 + timedelta(hours=3)
    await store_events(conn, [storm(T0, d)])
    await store_events(conn, [storm(T0, d, ended=True)])
    assert json.loads(await conn.fetchval("SELECT data FROM storms"))["ended"] is True
    await store_events(conn, [storm(T0, d)])  # current again, same datemodified
    data = json.loads(await conn.fetchval("SELECT data FROM storms"))
    assert "ended" not in data
