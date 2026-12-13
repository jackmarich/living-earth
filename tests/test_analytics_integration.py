"""Analytics against the dev Postgres (synthetic rows in a throwaway database)."""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio

import analytics.main as am
from analytics.detector import Detector, Hit
from analytics.emergency import detect_emergency
from analytics.episodes import episode_id, reconcile
from shared.events import Event
from writer.migrate import migrate
from writer.store import store_events

pytestmark = pytest.mark.integration

ADMIN_URL = os.environ.get(
    "DATABASE_URL", "postgresql://living:living@localhost:5432/living"
)

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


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


@pytest_asyncio.fixture
async def conn(db_url):
    c = await asyncpg.connect(db_url)
    try:
        yield c
    finally:
        await c.close()


def plane(eid, t, lon, lat, alt_m, squawk=None, callsign=None) -> Event:
    attrs = {}
    if squawk is not None:
        attrs["squawk"] = squawk
    if callsign is not None:
        attrs["callsign"] = callsign
    return Event(
        source="adsbfi", kind="aircraft", entity_id=eid, observed_at=t, received_at=t,
        lon=lon, lat=lat, alt_m=alt_m, speed_ms=200.0, heading_deg=90.0, attrs=attrs,
    )  # fmt: skip


def ago(seconds: float) -> datetime:
    return NOW - timedelta(seconds=seconds)


def hit(
    subject="4ca1d2", started_at=NOW, label="x", lon=1.0, lat=2.0, **details
) -> Hit:
    return Hit(subject, "aircraft", subject, label, started_at, lon, lat, details)


async def rows(conn):
    return await conn.fetch("SELECT * FROM anomalies ORDER BY id")


async def test_migration_005_tables(conn):
    assert await conn.fetchval("SELECT to_regclass('anomalies') IS NOT NULL")
    assert await conn.fetchval("SELECT to_regclass('port_counts') IS NOT NULL")
    ins = (
        "INSERT INTO anomalies (id, type, entity_kind, label, started_at, updated_at, lon, lat) "
        "VALUES ($1, 'circling', 'aircraft', 'x', now(), now(), 0, 0)"
    )
    await conn.execute(ins, "circling:abc:1")
    with pytest.raises(asyncpg.UniqueViolationError):
        await conn.execute(ins, "circling:abc:2")


async def test_emergency_fires_on_two_latest(conn):
    await store_events(conn, [
        plane("4ca1d2", ago(300), 1.0, 50.0, 9000.0, "7700", "BAW12"),
        plane("4ca1d2", ago(120), 1.1, 50.1, 8800.0, "7700", "BAW12"),
    ])  # fmt: skip
    hits = await detect_emergency(conn, NOW)
    assert len(hits) == 1
    h = hits[0]
    assert h.label == "BAW12: squawk 7700, General emergency"
    assert h.started_at == ago(300)
    assert (h.lon, h.lat) == pytest.approx((1.1, 50.1))
    assert h.details["alt_m"] == pytest.approx(8800.0)


async def test_emergency_quiet_cases(conn):
    await store_events(conn, [
        # latest is back to normal after an earlier 7700
        plane("a1", ago(300), 1.0, 50.0, 9000.0, "7700"),
        plane("a1", ago(120), 1.0, 50.0, 9000.0, "1200"),
        # a single 7700 sample
        plane("b2", ago(120), 2.0, 50.0, 9000.0, "7700"),
        # two 7700 samples but the older one is outside the window
        plane("c3", NOW - timedelta(minutes=11), 3.0, 50.0, 9000.0, "7700"),
        plane("c3", ago(120), 3.0, 50.0, 9000.0, "7700"),
        # no squawk at all
        plane("d4", ago(300), 4.0, 50.0, 9000.0),
        plane("d4", ago(120), 4.0, 50.0, 9000.0),
        # older 7700, newest has no squawk
        plane("e5", ago(300), 5.0, 50.0, 9000.0, "7700"),
        plane("e5", ago(120), 5.0, 50.0, 9000.0),
        # older has no squawk, newest 7700
        plane("f6", ago(300), 6.0, 50.0, 9000.0),
        plane("f6", ago(120), 6.0, 50.0, 9000.0, "7700"),
    ])  # fmt: skip
    assert await detect_emergency(conn, NOW) == []


async def test_reconcile_open_update_end(conn):
    h = hit(label="v1")
    r1 = await reconcile(conn, "emergency", [h], NOW, 60.0)
    assert (r1.opened, r1.updated, r1.ended) == (1, 0, 0)
    (row,) = await rows(conn)
    assert row["id"] == episode_id("emergency", "4ca1d2", NOW)
    assert row["ended_at"] is None

    t2 = NOW + timedelta(seconds=60)
    r2 = await reconcile(
        conn, "emergency", [hit(started_at=t2, label="v2", lon=5.0)], t2, 60.0
    )
    assert (r2.opened, r2.updated) == (0, 1)
    (row2,) = await rows(conn)
    assert row2["id"] == row["id"]
    assert row2["started_at"] == NOW
    assert row2["updated_at"] == t2
    assert (row2["label"], row2["lon"]) == ("v2", 5.0)

    t3 = NOW + timedelta(seconds=120)
    r3 = await reconcile(conn, "emergency", [], t3, 60.0)
    assert r3.ended == 1
    (row3,) = await rows(conn)
    assert row3["ended_at"] == t3


async def test_reconcile_not_ended_before_grace(conn):
    await reconcile(conn, "emergency", [hit()], NOW, 60.0)
    r = await reconcile(conn, "emergency", [], NOW + timedelta(seconds=20), 60.0)
    assert r.ended == 0
    (row,) = await rows(conn)
    assert row["ended_at"] is None


async def test_reconcile_same_id_after_restart(conn):
    await reconcile(conn, "emergency", [hit(started_at=NOW)], NOW, 60.0)
    t2 = NOW + timedelta(seconds=60)
    # A fresh process sees the hit with a different started_at (its window moved).
    await reconcile(conn, "emergency", [hit(started_at=t2)], t2, 60.0)
    got = await rows(conn)
    assert [r["id"] for r in got] == [episode_id("emergency", "4ca1d2", NOW)]


async def test_reconcile_reopens_recent(conn):
    await reconcile(conn, "emergency", [hit()], NOW, 60.0)
    t_end = NOW + timedelta(seconds=120)
    await reconcile(conn, "emergency", [], t_end, 60.0)

    t1 = t_end + timedelta(seconds=60)
    r = await reconcile(conn, "emergency", [hit(started_at=t1)], t1, 60.0)
    assert r.reopened == 1
    (row,) = await rows(conn)
    assert row["id"] == episode_id("emergency", "4ca1d2", NOW)
    assert row["ended_at"] is None

    # End it again, then come back after more than two intervals: a new episode.
    t_end2 = t1 + timedelta(seconds=120)
    await reconcile(conn, "emergency", [], t_end2, 60.0)
    t2 = t_end2 + timedelta(seconds=200)
    r = await reconcile(conn, "emergency", [hit(started_at=t2)], t2, 60.0)
    assert (r.opened, r.reopened) == (1, 0)
    ids = [x["id"] for x in await rows(conn)]
    assert ids == sorted(
        [episode_id("emergency", "4ca1d2", NOW), episode_id("emergency", "4ca1d2", t2)]
    )


async def test_statement_timeout_set(db_url):
    async def detect(conn, now):
        return [hit(timeout=await conn.fetchval("SHOW statement_timeout"))]

    pool = await asyncpg.create_pool(db_url, min_size=0, max_size=1)
    stop = asyncio.Event()

    class Redis:
        async def hset(self, *a, **k):
            pass

    async def sleep(s):
        stop.set()

    try:
        await am.run_detector(
            Detector("emergency", 60.0, detect), pool, Redis(), asyncio.Lock(), stop,
            sleep=sleep, utcnow=lambda: NOW,
        )  # fmt: skip
        async with pool.acquire() as c:
            (row,) = await rows(c)
    finally:
        await pool.close()
    assert row["details"] == '{"timeout": "10s"}'
