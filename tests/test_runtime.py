import asyncio
from datetime import UTC, datetime, timedelta

import fakeredis.aioredis
import pytest

from collectors.runtime import FetchRecord, UpstreamError, run_polling
from shared.events import Event
from shared.streams import FETCH_STREAM


@pytest.fixture
async def redis():
    r = fakeredis.aioredis.FakeRedis()
    yield r
    await r.aclose()


def events(n, lag=5):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return [
        Event(
            source="usgs",
            kind="earthquake",
            entity_id=str(i),
            observed_at=now - timedelta(seconds=lag),
            received_at=now,
            lon=0.0,
            lat=0.0,
        )
        for i in range(n)
    ]


async def run(redis, results, *, interval=60.0, sleep=None, source="usgs"):
    """Run the loop through `results` (exceptions raised, lists returned), then stop."""
    stop = asyncio.Event()
    it = iter(results)
    remaining = len(results)
    sleeps: list[float] = []

    async def fetch():
        nonlocal remaining
        r = next(it)
        remaining -= 1
        if remaining == 0:
            stop.set()
        if isinstance(r, Exception):
            raise r
        return r

    async def fake_sleep(s):
        sleeps.append(s)

    await asyncio.wait_for(
        run_polling(
            source=source,
            fetch=fetch,
            interval=lambda: interval,
            redis=redis,
            stop=stop,
            sleep=sleep or fake_sleep,
        ),
        timeout=5,
    )
    return sleeps


async def records(redis):
    return [FetchRecord.from_fields(f) for _, f in await redis.xrange(FETCH_STREAM)]


async def test_polling_success_records_fetch(redis):
    await run(redis, [events(3)])
    recs = await records(redis)
    assert len(recs) == 1
    r = recs[0]
    assert r.ok and r.cause == "ok" and r.n_events == 3 and r.source == "usgs"
    assert r.lag_s == 5.0
    assert await redis.xlen("events:earthquake") == 3


async def test_upstream_error_recorded_and_loop_survives(redis):
    await run(redis, [UpstreamError("HTTP 503"), events(1)])
    recs = await records(redis)
    assert [r.cause for r in recs[:2]] == ["upstream", "ok"]
    assert not recs[0].ok and "503" in recs[0].detail


async def test_internal_error_recorded_and_loop_survives(redis):
    await run(redis, [KeyError("x"), events(1)])
    assert [r.cause for r in (await records(redis))[:2]] == ["internal", "ok"]


async def test_backoff_doubles_and_caps(redis):
    sleeps = await run(redis, [UpstreamError("x")] * 6)
    assert sleeps == [120, 240, 480, 600, 600]


async def test_success_resets_backoff_and_sleeps_interval(redis):
    sleeps = await run(redis, [UpstreamError("x"), events(1), events(1)])
    assert sleeps[0] == 120
    assert 59 < sleeps[1] <= 60  # fixed rate: minus the (tiny) time the poll took


async def test_health_hash_updated(redis):
    await run(redis, [events(2), UpstreamError("boom")])
    h = {
        k.decode(): v.decode() for k, v in (await redis.hgetall("health:usgs")).items()
    }
    assert h["last_ok_at"]
    assert h["last_error_at"] and h["last_error"] == "boom"
    assert h["last_n_events"] == "2"


async def test_stop_interrupts_wait(redis):
    stop = asyncio.Event()

    async def fetch():
        stop.set()
        return events(1)

    await asyncio.wait_for(
        run_polling(
            source="usgs", fetch=fetch, interval=lambda: 3600, redis=redis, stop=stop
        ),
        timeout=2,
    )


def test_fetch_record_roundtrip():
    r = FetchRecord(
        "usgs", datetime(2026, 1, 1, tzinfo=UTC), False, "upstream", "d", 0, 12, None
    )
    assert (
        FetchRecord.from_fields(
            {k.encode(): v.encode() for k, v in r.to_fields().items()}
        )
        == r
    )


async def test_backoff_survives_very_long_outage(redis):
    sleeps = await run(redis, [UpstreamError("x")] * 1101)
    assert len(sleeps) == 1100
    assert sleeps[:4] == [120, 240, 480, 600]
    assert set(sleeps[3:]) == {600}


async def test_fixed_rate_cadence_subtracts_request_time(redis):
    """The interval is start-to-start: a 0.4 s request leaves 0.7 s of a 1.1 s cadence."""
    stop = asyncio.Event()
    clock = [100.0]
    durations = iter([0.4, 2.0, 0.0])
    sleeps: list[float] = []

    async def fetch():
        clock[0] += next(durations)
        if len(sleeps) == 2:
            stop.set()
        return events(1)

    async def fake_sleep(s):
        sleeps.append(round(s, 6))
        clock[0] += s

    await asyncio.wait_for(
        run_polling(
            source="usgs",
            fetch=fetch,
            interval=lambda: 1.1,
            redis=redis,
            stop=stop,
            sleep=fake_sleep,
            clock=lambda: clock[0],
        ),
        timeout=5,
    )
    assert sleeps == [0.7, 0.0]
