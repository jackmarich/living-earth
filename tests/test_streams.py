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
