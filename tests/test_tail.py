from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import fakeredis
import pytest

from api.live_state import LiveState
from api.tail import STREAMS, TailHealth, note_stream_ids, tail
from shared.events import Event
from shared.streams import publish

T = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def plane(eid: str) -> Event:
    return Event(
        source="adsbfi", kind="aircraft", entity_id=eid, observed_at=T, received_at=T,
        lon=1.0, lat=2.0, attrs={"callsign": "X"},
    )  # fmt: skip


@pytest.fixture
async def redis():
    r = fakeredis.FakeAsyncRedis()
    yield r
    await r.aclose()


async def wait_for(cond, timeout=3.0):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        assert asyncio.get_running_loop().time() < end, "timed out"
        await asyncio.sleep(0.02)


async def test_note_stream_ids_empty_and_populated(redis):
    assert await note_stream_ids(redis) == {k: "0-0" for k in STREAMS}
    await publish(redis, [plane("a")])
    ids = await note_stream_ids(redis)
    assert ids[STREAMS[0]] != "0-0" and ids[STREAMS[1]] == "0-0"


async def test_tail_applies_only_entries_after_noted_ids(redis):
    await publish(redis, [plane("old")])
    ids = await note_stream_ids(redis)
    live, health = LiveState(), TailHealth()
    task = asyncio.create_task(tail(redis, live, health, ids, block_ms=50))
    try:
        await publish(redis, [plane("new")])
        await wait_for(lambda: live.counts()["aircraft"] == 1)
        rows = live.snapshot({"aircraft"})["layers"]["aircraft"]["rows"]
        assert [r[0] for r in rows] == ["new"]
        assert health.ok
    finally:
        task.cancel()


async def test_malformed_entries_skipped_tail_survives(redis):
    live, health = LiveState(), TailHealth()
    task = asyncio.create_task(tail(redis, live, health, None, block_ms=50))
    try:
        await asyncio.sleep(0.1)
        await redis.xadd(STREAMS[0], {"garbage": "1"})
        await redis.xadd(STREAMS[0], {**plane("x").to_fields(), "lon": "not-a-number"})
        await redis.xadd(STREAMS[0], {**plane("y").to_fields(), "attrs": "{broken"})
        await publish(redis, [plane("good")])
        await wait_for(lambda: live.counts()["aircraft"] == 1)
        assert health.skipped == 3
        assert not task.done()
    finally:
        task.cancel()


async def test_tail_restarts_with_backoff_and_flags_health():
    calls = 0

    class Flaky:
        async def xrevrange(self, key, count=1):
            return []

        async def xread(self, ids, count=None, block=None):
            nonlocal calls
            calls += 1
            if calls <= 2:
                raise ConnectionError("redis down")
            await asyncio.sleep(0.01)
            return []

    live, health = LiveState(), TailHealth()
    task = asyncio.create_task(tail(Flaky(), live, health, None, backoff_start=0.01))
    try:
        await wait_for(lambda: calls >= 3 and health.ok)
        assert health.restarts == 2
        assert health.last_error and "redis down" in health.last_error
    finally:
        task.cancel()


def test_fires_are_tailed_and_written():
    from writer.main import STREAMS as WRITER_STREAMS

    assert "events:fire" in STREAMS and "events:fire" in WRITER_STREAMS


def test_storms_are_tailed_and_written():
    from writer.main import STREAMS as WRITER_STREAMS

    assert "events:storm" in STREAMS and "events:storm" in WRITER_STREAMS
