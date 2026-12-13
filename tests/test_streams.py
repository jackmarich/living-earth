from datetime import UTC, datetime

import fakeredis.aioredis
import pytest

from shared.events import Event
from shared.streams import FETCH_STREAM, publish, stream_key


@pytest.fixture
async def redis():
    r = fakeredis.aioredis.FakeRedis()
    yield r
    await r.aclose()


def ev(kind, source, eid):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return Event(
        source=source,
        kind=kind,
        entity_id=eid,
        observed_at=now,
        received_at=now,
        lon=1.0,
        lat=2.0,
    )


def test_stream_key():
    assert stream_key("aircraft") == "events:aircraft"
    assert FETCH_STREAM == "fetches"


async def test_publish_writes_to_kind_stream(redis):
    n = await publish(
        redis,
        [
            ev("aircraft", "opensky", "a"),
            ev("aircraft", "opensky", "b"),
            ev("earthquake", "usgs", "q"),
        ],
    )
    assert n == 3
    assert await redis.xlen("events:aircraft") == 2
    assert await redis.xlen("events:earthquake") == 1
    assert int(await redis.get("stats:events_total")) == 3
    assert int(await redis.get("stats:events_total:opensky")) == 2
    assert int(await redis.get("stats:events_total:usgs")) == 1
    _, fields = (await redis.xrange("events:earthquake"))[0]
    assert Event.from_fields(fields).entity_id == "q"


async def test_publish_empty(redis):
    assert await publish(redis, []) == 0


async def test_publish_counts_events_per_utc_day(redis):
    from shared.streams import day_key

    await publish(redis, [ev("aircraft", "adsbfi", "a"), ev("aircraft", "adsbfi", "b")])
    key = day_key(datetime.now(UTC))
    assert key == f"stats:events_day:{datetime.now(UTC):%Y-%m-%d}"
    assert int(await redis.get(key)) == 2
    assert 0 < await redis.ttl(key) <= 3 * 86400


def test_maxlen_per_kind():
    from shared.streams import EVENTS_MAXLEN, stream_maxlen

    assert stream_maxlen("fire") == 50_000
    assert stream_maxlen("vessel") == 100_000
    assert stream_maxlen("aircraft") == EVENTS_MAXLEN == 200_000
    assert stream_maxlen("earthquake") == 200_000


async def test_publish_trims_each_stream_to_its_kind_maxlen(redis, monkeypatch):
    from redis.asyncio.client import Pipeline

    calls = []
    real = Pipeline.xadd

    def spy(self, name, fields, *args, maxlen=None, **kw):
        calls.append((name, maxlen, kw.get("approximate")))
        return real(self, name, fields, *args, maxlen=maxlen, **kw)

    monkeypatch.setattr(Pipeline, "xadd", spy)
    await publish(
        redis,
        [
            ev("fire", "firms", "f"),
            ev("vessel", "openwaters", "v"),
            ev("aircraft", "adsbfi", "a"),
            ev("earthquake", "usgs", "q"),
        ],
    )
    assert calls == [
        ("events:fire", 50_000, True),
        ("events:vessel", 100_000, True),
        ("events:aircraft", 200_000, True),
        ("events:earthquake", 200_000, True),
    ]
    assert await redis.xlen("events:fire") == 1
