import itertools
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fakeredis.aioredis
import httpx
import pytest
import respx

from collectors.adsbfi import (
    ADSBFI_URL,
    LatestSeen,
    fetch_tile,
    make_fetch,
    parse_adsbfi,
)
from collectors.runtime import UpstreamError
from collectors.tiles import Tile

DOC = json.loads((Path(__file__).parent / "fixtures" / "adsbfi_point.json").read_text())
NOW = datetime(2026, 12, 13, tzinfo=UTC)
TILE = Tile("r00c00", 51.47, -0.45)
TILE_URL = ADSBFI_URL.format(lat=TILE.lat, lon=TILE.lon, dist=250)


def by_id(events):
    return {e.entity_id: e for e in events}


def raw(hex_):
    return next(a for a in DOC["ac"] if a["hex"] == hex_)


def test_parse_units():
    ac = raw("34760b")
    e = by_id(parse_adsbfi(DOC, NOW))["34760b"]
    assert (e.source, e.kind) == ("adsbfi", "aircraft")
    assert abs(e.alt_m - ac["alt_geom"] * 0.3048) < 0.5
    assert abs(e.speed_ms - ac["gs"] * 0.514444) < 0.01
    assert e.heading_deg == ac["track"]
    assert (e.lon, e.lat) == (ac["lon"], ac["lat"])
    assert e.received_at == NOW
    assert e.attrs["callsign"] == "TOM057"
    assert e.attrs["registration"] == "EC-ODR"
    assert e.attrs["type"] == "A333"
    assert e.attrs["category"] == "A5"
    assert e.attrs["squawk"] == "7644"
    assert e.attrs["on_ground"] is False


def test_parse_baro_altitude_fallback():
    ac = raw("4078b8")
    assert "alt_geom" not in ac
    assert (
        abs(by_id(parse_adsbfi(DOC, NOW))["4078b8"].alt_m - ac["alt_baro"] * 0.3048)
        < 0.5
    )


def test_parse_ground():
    e = by_id(parse_adsbfi(DOC, NOW))["4b181a"]
    assert e.attrs["on_ground"] is True
    assert e.alt_m == 0.0


def test_parse_omits_missing_attrs():
    e = by_id(parse_adsbfi(DOC, NOW))["42592e"]
    assert "squawk" not in e.attrs
    assert "type" in e.attrs


def test_parse_skips_no_position():
    ids = by_id(parse_adsbfi(DOC, NOW))
    assert "a1b2c3" not in ids
    assert len(ids) == len(DOC["ac"]) - 1
    assert all((e.lon, e.lat) != (0.0, 0.0) for e in ids.values())


def test_parse_missing_motion_is_none():
    e = by_id(parse_adsbfi(DOC, NOW))["3c6444"]
    assert e.speed_ms is None
    assert e.heading_deg is None


def test_parse_observed_at_uses_seen_pos():
    ac = raw("34760b")
    e = by_id(parse_adsbfi(DOC, NOW))["34760b"]
    expected = datetime.fromtimestamp(DOC["now"] / 1000, UTC) - timedelta(
        seconds=ac["seen_pos"]
    )
    assert e.observed_at == expected
    assert e.observed_at.year == 2026  # `now` is milliseconds


def test_parse_without_now_falls_back_to_received_at():
    doc = {"ac": [{"hex": "ABC123", "lat": 1.0, "lon": 2.0}]}
    e = parse_adsbfi(doc, NOW)[0]
    assert e.observed_at == NOW
    assert e.entity_id == "abc123"


def test_latest_seen_drops_duplicate():
    seen = LatestSeen()
    e = parse_adsbfi(DOC, NOW)[0]
    assert seen.is_newer(e) is True
    assert seen.is_newer(e) is False
    older = type(e)(
        **{**e.__dict__, "observed_at": e.observed_at - timedelta(seconds=5)}
    )
    newer = type(e)(
        **{**e.__dict__, "observed_at": e.observed_at + timedelta(seconds=5)}
    )
    assert seen.is_newer(older) is False
    assert seen.is_newer(newer) is True


def test_latest_seen_prunes_old_entries():
    e = parse_adsbfi(DOC, NOW)[0]
    clock = [e.observed_at]
    seen = LatestSeen(clock=lambda: clock[0])
    seen.is_newer(e)
    clock[0] = e.observed_at + timedelta(hours=2)
    other = parse_adsbfi(DOC, NOW)[1]
    seen.is_newer(other)  # triggers the prune
    assert e.entity_id not in seen._newest
    assert seen.is_newer(e) is True


@respx.mock
async def test_fetch_ok_sends_user_agent():
    route = respx.get(TILE_URL).respond(200, json=DOC)
    async with httpx.AsyncClient() as c:
        events = await fetch_tile(c, TILE)
    assert len(events) == len(DOC["ac"]) - 1
    assert (
        route.calls.last.request.headers["user-agent"]
        == "living-earth/0.1 (portfolio project)"
    )


@respx.mock
async def test_fetch_429_is_upstream():
    respx.get(TILE_URL).respond(429)
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError, match="429"):
            await fetch_tile(c, TILE)


@respx.mock
async def test_fetch_html_is_upstream():
    respx.get(TILE_URL).respond(
        200, text="<html>nope</html>", headers={"content-type": "text/html"}
    )
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError):
            await fetch_tile(c, TILE)


@respx.mock
@pytest.mark.parametrize("body", [{}, {"ac": None}, {"ac": [1]}, []])
async def test_fetch_malformed_is_upstream(body):
    respx.get(TILE_URL).respond(200, json=body)
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError):
            await fetch_tile(c, TILE)


@respx.mock
@pytest.mark.parametrize("seen_pos", ["1e300", "-1e300"])
async def test_fetch_overflow_is_upstream(seen_pos):
    body = (
        '{"now": 1797138202002, "ac": [{"hex": "a", "lat": 1, "lon": 2, "seen_pos": '
        + seen_pos
        + "}]}"
    )
    respx.get(TILE_URL).respond(
        200, content=body, headers={"content-type": "application/json"}
    )
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError):
            await fetch_tile(c, TILE)


@respx.mock
async def test_fetch_timeout_is_upstream():
    respx.get(TILE_URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError):
            await fetch_tile(c, TILE)


@respx.mock
async def test_collector_fetch_dedups_and_writes_coverage():
    respx.get(url__regex=r"https://opendata\.adsb\.fi/api/v3/.*").respond(200, json=DOC)
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        fetch = make_fetch(c, redis)
        first = await fetch()
        second = await fetch()  # different tile, same aircraft: all duplicates
    assert len(first) == len(DOC["ac"]) - 1
    assert second == []
    health = {
        k.decode(): v.decode()
        for k, v in (await redis.hgetall("health:adsbfi")).items()
    }
    assert int(health["tiles"]) > 500
    assert health["fetched_last_10min"] == "2"


@respx.mock
async def test_redis_error_does_not_fail_fetch():
    respx.get(url__regex=r"https://opendata\.adsb\.fi/api/v3/.*").respond(200, json=DOC)

    class Broken:
        async def hgetall(self, *a, **k):
            raise ConnectionError("redis down")

        async def hset(self, *a, **k):
            raise ConnectionError("redis down")

    async with httpx.AsyncClient() as c:
        assert len(await make_fetch(c, Broken())()) == len(DOC["ac"]) - 1


@respx.mock
async def test_failed_tile_is_not_retried_immediately():
    route = respx.get(url__regex=r"https://opendata\.adsb\.fi/api/v3/.*").respond(429)
    async with httpx.AsyncClient() as c:
        fetch = make_fetch(c, fakeredis.aioredis.FakeRedis())
        for _ in range(2):
            with pytest.raises(UpstreamError):
                await fetch()
    urls = {str(call.request.url) for call in route.calls}
    assert len(urls) == 2


def _doc(*acs):
    return {"now": 1797138202002, "ac": list(acs)}


@pytest.mark.parametrize(
    "bad",
    [
        {"lat": 1, "lon": 2},
        {"hex": None, "lat": 1, "lon": 2},
        {"hex": 12345, "lat": 1, "lon": 2},
        {"hex": "", "lat": 1, "lon": 2},
        {"hex": "bad", "lat": 91, "lon": 2},
        {"hex": "bad", "lat": -90.5, "lon": 2},
        {"hex": "bad", "lat": 1, "lon": 180.5},
        {"hex": "bad", "lat": 1, "lon": -181},
    ],
)
def test_parse_skips_bad_entry_keeps_rest(bad):
    events = parse_adsbfi(_doc(bad, {"hex": "GOOD", "lat": 1, "lon": 2}), NOW)
    assert [e.entity_id for e in events] == ["good"]


def test_parse_keeps_boundary_coordinates():
    events = parse_adsbfi(
        _doc(
            {"hex": "a", "lat": 90, "lon": -180}, {"hex": "b", "lat": -90, "lon": 180}
        ),
        NOW,
    )
    assert len(events) == 2


@respx.mock
async def test_fetch_survives_bad_entry():
    respx.get(TILE_URL).respond(
        200, json=_doc({"lat": 1, "lon": 2}, {"hex": "ok", "lat": 1, "lon": 2})
    )
    async with httpx.AsyncClient() as c:
        assert [e.entity_id for e in await fetch_tile(c, TILE)] == ["ok"]


@respx.mock
async def test_collector_persists_and_restores_tile_state():
    respx.get(url__regex=r"https://opendata\.adsb\.fi/api/v3/.*").respond(200, json=DOC)
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        await make_fetch(c, redis)()
        saved = await redis.hgetall("tiles:adsbfi")
        assert len(saved) == 1
        ((tile_id, value),) = saved.items()
        assert value.decode().split(",")[1] == str(len(DOC["ac"]) - 1)
        # a fresh process: the known-busy tile is due (score >> unknown tiles), so it is refetched first
        fetch2 = make_fetch(c, redis)
        await redis.hset(
            "tiles:adsbfi", tile_id, f"{datetime.now(UTC).timestamp() - 600:.0f},80"
        )
        await fetch2()
    urls = [str(call.request.url) for call in respx.calls]
    assert len(urls) == 2
    assert urls[0] == urls[1]


@respx.mock
async def test_collector_ignores_corrupt_saved_state():
    respx.get(url__regex=r"https://opendata\.adsb\.fi/api/v3/.*").respond(200, json=DOC)
    redis = fakeredis.aioredis.FakeRedis()
    await redis.hset(
        "tiles:adsbfi", mapping={"r00c00": "garbage", "nope": "1,2", "r00c01": "x,y"}
    )
    async with httpx.AsyncClient() as c:
        assert len(await make_fetch(c, redis)()) == len(DOC["ac"]) - 1


@respx.mock
async def test_requests_start_at_least_the_spacing_apart():
    """Even if the caller polls back to back, request starts are >= 1.1 s apart."""
    clock = [0.0]
    starts: list[float] = []

    def record(request):
        starts.append(clock[0])
        clock[0] += 0.3  # request latency
        return httpx.Response(200, json=DOC)

    async def fake_sleep(s):
        clock[0] += s

    respx.get(url__regex=r"https://opendata\.adsb\.fi/api/v3/.*").mock(
        side_effect=record
    )
    async with httpx.AsyncClient() as c:
        fetch = make_fetch(
            c, fakeredis.aioredis.FakeRedis(), sleep=fake_sleep, clock=lambda: clock[0]
        )
        for _ in range(4):
            await fetch()
    gaps = [b - a for a, b in itertools.pairwise(starts)]
    assert len(gaps) == 3 and all(g >= 1.1 - 1e-9 for g in gaps)
