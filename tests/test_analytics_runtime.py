"""Analytics runtime: episode ids, the detector loop, health (fakes only)."""

import asyncio
import contextlib
from datetime import UTC, datetime

import fakeredis.aioredis
import pytest

import analytics.main as am
from analytics.detector import Detector, VesselFeedDown
from analytics.episodes import episode_id
from analytics.health import HEALTH_KEY, record

T = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


class FakeConn:
    def __init__(self) -> None:
        self.statements: list[str] = []

    @contextlib.asynccontextmanager
    async def transaction(self):
        yield

    async def execute(self, sql: str, *args) -> None:
        self.statements.append(sql)


class FakePool:
    def __init__(self) -> None:
        self.conn = FakeConn()

    @contextlib.asynccontextmanager
    async def acquire(self):
        yield self.conn


@pytest.fixture
def redis():
    return fakeredis.aioredis.FakeRedis(decode_responses=True)


@pytest.fixture(autouse=True)
def no_reconcile(monkeypatch):
    async def fake_reconcile(conn, type, hits, now, interval_s):
        return None

    monkeypatch.setattr(am, "reconcile", fake_reconcile)


def test_episode_id_format():
    assert episode_id("circling", "4ca1d2", T) == "circling:4ca1d2:1797163200"


async def test_run_detector_fixed_rate(redis):
    clock = [0.0]
    sleeps: list[float] = []
    stop = asyncio.Event()

    async def detect(conn, now):
        clock[0] += 5.0  # the detector takes 5 s
        return []

    async def sleep(s):
        sleeps.append(s)
        stop.set()

    det = Detector("emergency", 60.0, detect)
    await am.run_detector(
        det, FakePool(), redis, asyncio.Lock(), stop,
        sleep=sleep, clock=lambda: clock[0], utcnow=lambda: T,
    )  # fmt: skip
    assert sleeps == [55.0]


async def test_detector_error_recorded_and_loop_continues(redis):
    stop = asyncio.Event()
    calls = 0

    async def detect(conn, now):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")
        return []

    waits: list[float] = []

    async def sleep(s):
        waits.append(s)
        if len(waits) == 1:
            assert (
                await redis.hget(HEALTH_KEY, "emergency.last_error")
                == "RuntimeError: boom"
            )
        else:
            stop.set()

    det = Detector("emergency", 60.0, detect)
    await am.run_detector(
        det, FakePool(), redis, asyncio.Lock(), stop,
        sleep=sleep, clock=lambda: 0.0, utcnow=lambda: T,
    )  # fmt: skip
    assert waits == [60.0, 60.0]  # a failure waits one full interval
    h = await redis.hgetall(HEALTH_KEY)
    assert h["emergency.last_ok_at"] == T.isoformat()
    assert h["emergency.last_n"] == "0"
    assert h["emergency.interval_s"] == "60.0"


async def test_vessel_feed_down_is_a_quiet_failure(redis, monkeypatch, caplog):
    reconciled: list[str] = []

    async def fake_reconcile(conn, type, hits, now, interval_s):
        reconciled.append(type)

    monkeypatch.setattr(am, "reconcile", fake_reconcile)
    stop = asyncio.Event()

    async def detect(conn, now):
        raise VesselFeedDown("recent_vessels has 12 rows < 5000")

    waits: list[float] = []

    async def sleep(s):
        waits.append(s)
        stop.set()

    det = Detector("port_congestion", 900.0, detect)
    with caplog.at_level("WARNING", logger="analytics.main"):
        await am.run_detector(
            det, FakePool(), redis, asyncio.Lock(), stop,
            sleep=sleep, clock=lambda: 0.0, utcnow=lambda: T,
        )  # fmt: skip
    assert reconciled == []  # active episodes are left alone
    assert waits == [900.0]  # a full interval, like any failure
    h = await redis.hgetall(HEALTH_KEY)
    assert (
        h["port_congestion.last_error"]
        == "VesselFeedDown: recent_vessels has 12 rows < 5000"
    )
    assert "port_congestion.last_ok_at" not in h
    (rec,) = [r for r in caplog.records if r.name == "analytics.main"]
    assert rec.levelname == "WARNING" and rec.exc_info is None
    assert "recent_vessels has 12 rows < 5000" in rec.getMessage()


async def test_run_detector_sets_session_limits(redis):
    stop = asyncio.Event()
    pool = FakePool()

    async def detect(conn, now):
        return []

    async def sleep(s):
        stop.set()

    await am.run_detector(
        Detector("emergency", 60.0, detect), pool, redis, asyncio.Lock(), stop,
        sleep=sleep, clock=lambda: 0.0, utcnow=lambda: T,
    )  # fmt: skip
    assert pool.conn.statements == [
        "SET LOCAL statement_timeout = '10s'",
        "SET LOCAL application_name = 'analytics'",
    ]


async def test_detectors_never_overlap(redis):
    inside = 0
    overlap = False
    stop = asyncio.Event()
    runs = {"emergency": 0, "circling": 0}

    def make(name):
        async def detect(conn, now):
            nonlocal inside, overlap
            inside += 1
            overlap = overlap or inside > 1
            for _ in range(5):
                await asyncio.sleep(0)
            inside -= 1
            runs[name] += 1
            return []

        return Detector(name, 0.0, detect)

    async def sleep(s):
        await asyncio.sleep(0)
        if min(runs.values()) >= 3:
            stop.set()

    lock = asyncio.Lock()
    pool = FakePool()
    await asyncio.wait_for(
        asyncio.gather(*(
            am.run_detector(make(n), pool, redis, lock, stop,
                            sleep=sleep, clock=lambda: 0.0, utcnow=lambda: T)
            for n in runs
        )),
        timeout=5,
    )  # fmt: skip
    assert not overlap
    assert min(runs.values()) >= 3


async def test_health_record_swallows_redis_errors():
    class Broken:
        async def hset(self, *a, **k):
            raise ConnectionError("down")

    await record(Broken(), "emergency", ok=True, now=T, interval_s=60.0)
