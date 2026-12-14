"""Analytics against the dev Postgres (synthetic rows in a throwaway database)."""

from __future__ import annotations

import asyncio
import math
import os
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio

import analytics.main as am
from analytics.circling import detect_circling
from analytics.config import KN_MS
from analytics.dark_ship import detect_dark_ships
from analytics.detector import Detector, Hit, VesselFeedDown
from analytics.emergency import detect_emergency
from analytics.episodes import episode_id, reconcile
from analytics.ports import detect_ports
from shared.events import Event
from shared.ports import load_major_ports
from writer.migrate import migrate
from writer.store import store_events

pytestmark = pytest.mark.integration

ADMIN_URL = os.environ.get(
    "DATABASE_URL", "postgresql://living:living@localhost:5432/living"
)

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_feed_floor(monkeypatch):
    """The synthetic scenes hold a handful of ships, far below the live-feed floor;
    the floor's own tests raise it again."""
    monkeypatch.setattr("analytics.ports.VESSEL_FEED_MIN_RECENT", 0)
    monkeypatch.setattr("analytics.dark_ship.VESSEL_FEED_MIN_RECENT", 0)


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


async def test_emergency_needs_two_samples_30s_apart(conn):
    await store_events(conn, [
        # overlapping circles: the same state twice, seconds apart
        plane("a1", ago(125), 1.0, 50.0, 9000.0, "7700"),
        plane("a1", ago(120), 1.0, 50.0, 9000.0, "7700"),
        # 29 s apart: still too close
        plane("b2", ago(149), 2.0, 50.0, 9000.0, "7700"),
        plane("b2", ago(120), 2.0, 50.0, 9000.0, "7700"),
        # an older 7700, but a normal code since then
        plane("c3", ago(300), 3.0, 50.0, 9000.0, "7700"),
        plane("c3", ago(200), 3.0, 50.0, 9000.0, "1200"),
        plane("c3", ago(125), 3.0, 50.0, 9000.0, "7700"),
        plane("c3", ago(120), 3.0, 50.0, 9000.0, "7700"),
    ])  # fmt: skip
    assert await detect_emergency(conn, NOW) == []


async def test_emergency_close_repeat_uses_an_older_sample(conn):
    await store_events(conn, [
        plane("a1", ago(150), 1.0, 50.0, 9000.0, "7700"),  # exactly 30 s before
        plane("a1", ago(120), 1.0, 50.0, 9000.0, "7700"),
        plane("b2", ago(300), 2.0, 50.0, 9000.0, "7600"),
        plane("b2", ago(125), 2.0, 50.0, 9000.0, "7600"),
        plane("b2", ago(120), 2.1, 50.0, 9000.0, "7600"),
    ])  # fmt: skip
    hits = {h.subject: h for h in await detect_emergency(conn, NOW)}
    assert set(hits) == {"a1", "b2"}
    assert hits["a1"].started_at == ago(150)
    assert hits["b2"].started_at == ago(300)
    assert (hits["b2"].lon, hits["b2"].lat) == pytest.approx((2.1, 50.0))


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


# --- circling detector ------------------------------------------------------

EARTH_R_KM = 6371.0088


def destination(lon, lat, bearing_rad, dist_km):
    """Point `dist_km` along `bearing_rad` from (lon, lat), on a sphere."""
    d = dist_km / EARTH_R_KM
    p1, l1 = math.radians(lat), math.radians(lon)
    p2 = math.asin(
        math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(bearing_rad)
    )
    l2 = l1 + math.atan2(
        math.sin(bearing_rad) * math.sin(d) * math.cos(p1),
        math.cos(d) - math.sin(p1) * math.sin(p2),
    )
    return (math.degrees(l2) + 540) % 360 - 180, math.degrees(p2)


def times(n, span_s, end_ago_s):
    """n evenly spaced times over span_s, the last one end_ago_s before NOW."""
    return [ago(end_ago_s + span_s * (n - 1 - i) / (n - 1)) for i in range(n)]


def circle(eid, lon, lat, radius_km, loops, n, alt_m, span_s, end_ago_s=30):
    """n points on a circle round (lon, lat), starting due north of it, `loops` laps."""
    out = []
    for i, t in enumerate(times(n, span_s, end_ago_s)):
        theta = 2 * math.pi * loops * i / n
        plon, plat = destination(lon, lat, theta, radius_km)
        out.append(plane(eid, t, plon, plat, alt_m, callsign="RCH123"))
    return out


def line(eid, lon, lat, length_km, n, alt_m, span_s, end_ago_s=30):
    out = []
    for i, t in enumerate(times(n, span_s, end_ago_s)):
        plon, plat = destination(lon, lat, math.pi / 2, length_km * i / (n - 1))
        out.append(plane(eid, t, plon, plat, alt_m))
    return out


def firing(eid="ae1234", lon=10.0, lat=45.0, alt_m=3000.0, **kw):
    return circle(eid, lon, lat, 4.0, 3, 24, alt_m, 28 * 60, **kw)


async def test_circling_fires(conn):
    await store_events(conn, firing())
    (h,) = await detect_circling(conn, NOW)
    assert h.label == "RCH123 circling"
    assert (h.subject, h.entity_kind, h.entity_id) == ("ae1234", "aircraft", "ae1234")
    assert 65 <= h.details["path_km"] <= 76
    assert 7.5 <= h.details["radius_km"] <= 8.5
    assert h.details["samples"] == 24
    assert h.details["window_min"] == 30
    assert h.details["median_alt_m"] == 3000
    assert h.started_at == ago(30 + 28 * 60)


async def test_circling_straight_flight_quiet(conn):
    await store_events(conn, line("ae1234", 10.0, 45.0, 200.0, 24, 10000.0, 28 * 60))
    assert await detect_circling(conn, NOW) == []


async def test_circling_low_altitude_quiet(conn):
    await store_events(conn, firing(alt_m=300.0))
    assert await detect_circling(conn, NOW) == []


async def test_circling_null_altitude_quiet(conn):
    await store_events(conn, firing(alt_m=None))
    assert await detect_circling(conn, NOW) == []


async def test_circling_some_null_altitudes_fires(conn):
    evs = firing()
    evs = [
        replace(e, alt_m=None) if i % 4 == 0 else e for i, e in enumerate(evs)
    ]  # 6 of 24
    await store_events(conn, evs)
    assert len(await detect_circling(conn, NOW)) == 1


async def test_circling_gap_quiet(conn):
    evs = circle("ae1234", 10.0, 45.0, 4.0, 3, 24, 3000.0, 21 * 60)
    d = timedelta(seconds=420)  # push the first half back: one 7+ minute hole
    evs = [
        replace(e, observed_at=e.observed_at - d, received_at=e.received_at - d)
        if i < 12
        else e
        for i, e in enumerate(evs)
    ]
    await store_events(conn, evs)
    assert await detect_circling(conn, NOW) == []


async def test_circling_too_few_samples_quiet(conn):
    await store_events(conn, circle("ae1234", 10.0, 45.0, 4.0, 1, 7, 3000.0, 28 * 60))
    assert await detect_circling(conn, NOW) == []


async def test_circling_short_path_quiet(conn):
    await store_events(conn, circle("ae1234", 10.0, 45.0, 1.0, 2, 24, 3000.0, 28 * 60))
    assert await detect_circling(conn, NOW) == []


async def test_circling_old_window_ignored(conn):
    await store_events(conn, firing(end_ago_s=31 * 60))
    assert await detect_circling(conn, NOW) == []


async def test_circling_antimeridian(conn):
    await store_events(conn, firing(lon=180.0, lat=-10.0))
    (h,) = await detect_circling(conn, NOW)
    assert 7.5 <= h.details["radius_km"] <= 8.5
    assert 65 <= h.details["path_km"] <= 76


async def test_circling_near_pole(conn):
    await store_events(conn, firing(lon=20.0, lat=86.0))
    (h,) = await detect_circling(conn, NOW)
    assert 7.5 <= h.details["radius_km"] <= 8.5
    assert 65 <= h.details["path_km"] <= 76


# --- port congestion -------------------------------------------------------

RTM = next(p for p in load_major_ports() if p.code == "NLRTM")


def vessel(eid, age_s, speed_kn, dlat_km=0.0) -> Event:
    t = ago(age_s)
    return Event(
        source="openwaters", kind="vessel", entity_id=eid, observed_at=t, received_at=t,
        lon=RTM.lon, lat=RTM.lat + dlat_km / 111.19, speed_ms=speed_kn * KN_MS, heading_deg=0.0,
        attrs={"type": 70},
    )  # fmt: skip


async def stopped_at_rtm(conn, n, prefix="s"):
    await store_events(
        conn, [vessel(f"{prefix}{i}", 60, 0.1, i * 0.1) for i in range(n)]
    )


async def seed_counts(conn, hours, n, port="NLRTM", end_hours_ago=0):
    t = NOW - timedelta(hours=end_hours_ago)
    await conn.executemany(
        "INSERT INTO port_counts (port, at, n) VALUES ($1, $2, $3)",
        [(port, t - timedelta(minutes=15 * i), n) for i in range(int(hours * 4))],
    )


async def counted(conn):
    return {
        r["port"]: r["n"] for r in await conn.fetch("SELECT port, n FROM port_counts")
    }


async def test_port_counts_stopped_only(conn):
    async with conn.transaction():  # the temp table lives for one transaction
        await store_events(conn, [
            *[vessel(f"slow{i}", 60, 0.1, i) for i in range(5)],
            *[vessel(f"fast{i}", 60, 2.0, i) for i in range(2)],
            vessel("far", 60, 0.1, RTM.radius_km + 2),
            vessel("old", 40 * 60, 0.1),
            vessel("stop_after_move", 900, 8.0), vessel("stop_after_move", 60, 0.1),
            vessel("move_after_stop", 900, 0.1), vessel("move_after_stop", 60, 8.0),
        ])  # fmt: skip
        hits = await detect_ports(conn, NOW)
    assert hits == []
    c = await counted(conn)
    assert c["NLRTM"] == 6
    assert set(c) == {p.code for p in load_major_ports()}
    assert sum(c.values()) == 6


async def test_port_learning_no_anomaly(conn):
    await seed_counts(conn, 48, 5, end_hours_ago=0.25)
    await stopped_at_rtm(conn, 40)
    async with conn.transaction():
        assert await detect_ports(conn, NOW) == []
    assert (await counted(conn))["NLRTM"] == 40


async def test_port_busy_fires(conn):
    await seed_counts(conn, 80, 20, end_hours_ago=0.25)
    await stopped_at_rtm(conn, 31)
    async with conn.transaction():
        hits = await detect_ports(conn, NOW)
    assert len(hits) == 1
    h = hits[0]
    assert (h.subject, h.entity_kind, h.entity_id) == ("NLRTM", "port", None)
    assert h.label == "Rotterdam: 31 ships stopped (usual 20)"
    assert h.details["n"] == 31 and h.details["radius_km"] == 35
    assert (h.lon, h.lat) == (RTM.lon, RTM.lat)
    await reconcile(conn, "port_congestion", hits, NOW, 900.0)
    a = await conn.fetchrow("SELECT * FROM anomalies")
    assert a["id"].startswith("port_congestion:NLRTM:") and a["entity_id"] is None


async def test_port_busy_below_threshold_quiet(conn):
    await seed_counts(conn, 80, 20, end_hours_ago=0.25)
    await stopped_at_rtm(conn, 25)
    async with conn.transaction():
        assert await detect_ports(conn, NOW) == []


async def test_port_baseline_excludes_last_6h(conn):
    # Without the exclusion the 24 recent 60s outnumber the 22 older 20s and the median is 60.
    await seed_counts(conn, 5.5, 20, end_hours_ago=6.25)
    await seed_counts(conn, 6, 60, end_hours_ago=0.25)
    from shared.ports import PORT_BASELINE_SQL

    r = next(
        r for r in await conn.fetch(PORT_BASELINE_SQL, NOW) if r["port"] == "NLRTM"
    )
    assert r["baseline"] == 20
    assert r["latest_n"] == 60
    assert r["first_at"] == NOW - timedelta(hours=6.25) - timedelta(
        minutes=15 * (22 - 1)
    )


async def test_port_feed_down_stores_nothing_and_raises_nothing(conn, monkeypatch):
    monkeypatch.setattr("analytics.ports.VESSEL_FEED_MIN_RECENT", 32)
    await seed_counts(conn, 80, 20, end_hours_ago=0.25)
    await stopped_at_rtm(conn, 31)  # busy, but only 31 ships in the whole feed
    with pytest.raises(VesselFeedDown, match="recent_vessels has 31 rows < 32"):
        async with conn.transaction():
            await detect_ports(conn, NOW)
    assert (
        await conn.fetchval("SELECT count(*) FROM port_counts WHERE at = $1", NOW) == 0
    )


async def test_port_feed_at_the_floor_counts(conn, monkeypatch):
    monkeypatch.setattr("analytics.ports.VESSEL_FEED_MIN_RECENT", 31)
    await seed_counts(conn, 80, 20, end_hours_ago=0.25)
    await stopped_at_rtm(conn, 31)
    async with conn.transaction():
        assert len(await detect_ports(conn, NOW)) == 1
    assert (await counted(conn))["NLRTM"] == 31


async def test_port_counts_pruned(conn):
    await conn.execute(
        "INSERT INTO port_counts (port, at, n) VALUES ('NLRTM', $1, 3)",
        NOW - timedelta(days=31),
    )
    async with conn.transaction():
        await detect_ports(conn, NOW)
    assert (
        await conn.fetchval(
            "SELECT count(*) FROM port_counts WHERE at < $1", NOW - timedelta(days=30)
        )
        == 0
    )


# --- dark ship -------------------------------------------------------------

OPEN_SEA = (-30.0, 45.0)


def track(mmsi, lon, lat, last_t, n=8, every_s=1500, speed_kn=10.0, name="EVER GIVEN"):
    """n reports ending at last_t (a datetime), every_s apart, on a short line
    north-south that ends at (lon, lat)."""
    attrs = {"name": name} if name else {}
    out = []
    for i in range(n):
        t = last_t - timedelta(seconds=every_s * (n - 1 - i))
        out.append(Event(
            source="openwaters", kind="vessel", entity_id=mmsi, observed_at=t, received_at=t,
            lon=lon, lat=lat - 0.01 * (n - 1 - i),
            speed_ms=None if speed_kn is None else speed_kn * KN_MS,
            heading_deg=0.0, attrs=attrs,
        ))  # fmt: skip
    return out


def neighbours(k, lon, lat, within_km, age_s=60, prefix="nb", min_km=0.0):
    """k vessels with a report age_s old, min_km..within_km north-east of (lon, lat)."""
    out = []
    for i in range(k):
        nlon, nlat = destination(
            lon, lat, math.pi / 4, min_km + (within_km - min_km) * (i + 1) / k
        )
        t = ago(age_s)
        out.append(Event(
            source="openwaters", kind="vessel", entity_id=f"{prefix}{i}", observed_at=t,
            received_at=t, lon=nlon, lat=nlat, speed_ms=5.0, heading_deg=0.0, attrs={},
        ))  # fmt: skip
    return out


async def dark(conn):
    return await detect_dark_ships(conn, NOW)


async def seed_dark(conn, *, k=3, last_ago_h=3.0, at=OPEN_SEA, **kw):
    """The base case: one ship gone dark `last_ago_h` ago, k live neighbours."""
    last_t = NOW - timedelta(hours=last_ago_h)
    await store_events(
        conn, [*track("235000001", *at, last_t, **kw), *neighbours(k, *at, 20)]
    )


async def test_dark_ship_fires(conn):
    await seed_dark(conn)
    (h,) = await dark(conn)
    last_t = NOW - timedelta(hours=3)
    assert (h.subject, h.entity_kind, h.entity_id) == (
        "235000001",
        "vessel",
        "235000001",
    )
    assert h.started_at == last_t
    assert h.label == "EVER GIVEN stopped transmitting"
    assert (h.lon, h.lat) == pytest.approx(OPEN_SEA)
    d = h.details
    assert d["reports_3h"] == 8 and d["neighbours"] == 3
    assert d["last_report_at"] == last_t.isoformat()
    assert d["median_speed_kn"] == 10.0 and d["name"] == "EVER GIVEN"
    assert d["nearest_port_km"] > 1000


def feed_history(k, ages_s, prefix="feed"):
    """k ships far from the scene, each reporting at every age in ages_s."""
    return [
        Event(
            source="openwaters", kind="vessel", entity_id=f"{prefix}{i}", observed_at=ago(a),
            received_at=ago(a), lon=100.0 + i * 0.01, lat=-40.0, speed_ms=5.0,
            heading_deg=0.0, attrs={},
        )
        for i in range(k)
        for a in ages_s
    ]  # fmt: skip


async def test_dark_ship_feed_down_quiet(conn, monkeypatch):
    # The whole feed is the three neighbours: under a floor of 4 it is down.
    monkeypatch.setattr("analytics.dark_ship.VESSEL_FEED_MIN_RECENT", 4)
    await seed_dark(conn)
    with pytest.raises(VesselFeedDown, match="recent_vessels has 3 rows < 4"):
        await dark(conn)


async def test_dark_ship_feed_healthy_for_two_hours_fires(conn, monkeypatch):
    monkeypatch.setattr("analytics.dark_ship.VESSEL_FEED_MIN_RECENT", 5)
    await seed_dark(conn)
    # every 30 min slice of the last 2 h has 5 ships (the 3 neighbours report in slice 0 too)
    await store_events(conn, feed_history(5, [600, 2400, 4200, 6000]))
    assert len(await dark(conn)) == 1


async def test_dark_ship_feed_gap_in_the_last_two_hours_quiet(conn, monkeypatch):
    monkeypatch.setattr("analytics.dark_ship.VESSEL_FEED_MIN_RECENT", 5)
    await seed_dark(conn)
    # an outage 60-90 min ago: that slice is empty, so the silence may be the feed's
    await store_events(conn, feed_history(5, [600, 2400, 6000]))
    with pytest.raises(VesselFeedDown, match="60-90 min ago: 0 ships < 5"):
        await dark(conn)


async def test_dark_ship_feed_gap_just_before_recent_window_quiet(conn, monkeypatch):
    monkeypatch.setattr("analytics.dark_ship.VESSEL_FEED_MIN_RECENT", 5)
    await seed_dark(conn)
    # slice 0 comes from recent_vessels; a gap 30-60 min ago is still caught
    await store_events(conn, feed_history(5, [600, 4200, 6000]))
    with pytest.raises(VesselFeedDown, match="30-60 min ago: 0 ships < 5"):
        await dark(conn)


async def test_dark_ship_near_port_quiet(conn):
    at = (RTM.lon, RTM.lat + 10 / 111.19)  # 10 km north of Rotterdam
    await seed_dark(conn, at=at)
    assert await dark(conn) == []


async def test_dark_ship_port_clearance_boundary(conn):
    await seed_dark(conn, at=(RTM.lon, RTM.lat + 25 / 111.19))  # 25 km: clear
    (h,) = await dark(conn)
    assert 24 < h.details["nearest_port_km"] < 26


async def test_dark_ship_coverage_gap_quiet(conn):
    await seed_dark(conn, k=0)
    assert await dark(conn) == []


async def test_dark_ship_two_neighbours_quiet(conn):
    await seed_dark(conn, k=2)
    assert await dark(conn) == []


async def test_dark_ship_far_neighbours_quiet(conn):
    # Three vessels, but 35-45 km away: beyond the 30 km neighbour radius.
    await store_events(conn, [
        *track("235000001", *OPEN_SEA, NOW - timedelta(hours=3)),
        *neighbours(3, *OPEN_SEA, 45, min_km=35),
    ])  # fmt: skip
    assert await dark(conn) == []


async def test_dark_ship_stale_neighbours_quiet(conn):
    # Neighbours last reported 40 min ago: not "keep reporting".
    await store_events(conn, [
        *track("235000001", *OPEN_SEA, NOW - timedelta(hours=3)),
        *neighbours(3, *OPEN_SEA, 20, age_s=40 * 60),
    ])  # fmt: skip
    assert await dark(conn) == []


async def test_dark_ship_slow_quiet(conn):
    await seed_dark(conn, speed_kn=2.0)
    assert await dark(conn) == []


async def test_dark_ship_unknown_speed_quiet(conn):
    await seed_dark(conn, speed_kn=None)
    assert await dark(conn) == []


async def test_dark_ship_few_reports_quiet(conn):
    await seed_dark(conn, n=5)
    assert await dark(conn) == []


async def test_dark_ship_six_reports_fires(conn):
    await seed_dark(conn, n=6)
    (h,) = await dark(conn)
    assert h.details["reports_3h"] == 6


async def test_dark_ship_old_history_not_counted(conn):
    # 14 reports over 11 h, but only 4 fall in the 3 h before the last one.
    await seed_dark(conn, n=14, every_s=3000)
    assert await dark(conn) == []


async def test_dark_ship_silence_window(conn):
    await seed_dark(conn, last_ago_h=1.0)
    assert await dark(conn) == []  # still inside 2 h of silence: not yet dark


async def test_dark_ship_silence_too_long_quiet(conn):
    await seed_dark(conn, last_ago_h=13.0)
    assert await dark(conn) == []


async def test_dark_ship_silence_11h_fires(conn):
    await seed_dark(conn, last_ago_h=11.0)
    (h,) = await dark(conn)
    assert h.started_at == NOW - timedelta(hours=11)


async def test_dark_ship_no_name_label(conn):
    await seed_dark(conn, name=None)
    (h,) = await dark(conn)
    assert h.label == "MMSI 235000001 stopped transmitting"


async def test_dark_ship_ends_when_reporting_again(conn):
    await seed_dark(conn)
    hits = await dark(conn)
    await reconcile(conn, "dark_ship", hits, NOW, 300.0)
    (a,) = await rows(conn)
    assert a["ended_at"] is None and a["id"].startswith("dark_ship:235000001:")
    t2 = NOW + timedelta(seconds=300)
    await store_events(conn, [
        *track("235000001", *OPEN_SEA, NOW + timedelta(seconds=250), n=1),
    ])  # fmt: skip
    hits2 = await detect_dark_ships(conn, t2)
    assert hits2 == []
    await reconcile(conn, "dark_ship", hits2, t2, 300.0)
    (a2,) = await rows(conn)
    assert a2["ended_at"] == t2


async def test_dark_ship_neighbours_across_antimeridian(conn):
    last_t = NOW - timedelta(hours=3)
    await store_events(conn, [
        *track("235000001", 179.95, 10.0, last_t),
        *neighbours(3, -179.95, 10.0, 1),
    ])  # fmt: skip
    (h,) = await dark(conn)
    assert h.details["neighbours"] == 3
