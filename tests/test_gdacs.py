import copy
import json
from datetime import UTC, datetime
from pathlib import Path

import fakeredis.aioredis
import httpx
import pytest
import respx

from collectors.__main__ import REGISTRY
from collectors.gdacs import (
    CONE_MAX_POINTS,
    EVENTLIST_URL,
    GDACS_INTERVAL_S,
    GEOMETRY_URL,
    USER_AGENT,
    make_collector,
    parse_geometry,
    simplify_ring,
)
from collectors.runtime import UpstreamError

FIX = Path(__file__).parent / "fixtures"
EVENTLIST = json.loads((FIX / "gdacs_tc_eventlist.json").read_text())
GEOMETRY = json.loads((FIX / "gdacs_tc_geometry_1001338.json").read_text())
NOW = datetime(2026, 10, 25, 21, tzinfo=UTC)
CHAMPI = "1001338"


def ep(dt: datetime) -> float:
    return dt.timestamp()


def eventlist(current=(CHAMPI,), modified=None) -> dict:
    """The fixture (5 past events) with some marked current again."""
    body = copy.deepcopy(EVENTLIST)
    for f in body["features"]:
        p = f["properties"]
        if str(p["eventid"]) in current:
            p["iscurrent"] = "true"
            if modified:
                p["datemodified"] = modified
    return body


def mock(list_body=None, list_status=200, geometry=GEOMETRY):
    if list_status == 204:
        lr = respx.get(EVENTLIST_URL).respond(204)
    else:
        lr = respx.get(EVENTLIST_URL).respond(list_status, json=list_body)
    gr = respx.get(GEOMETRY_URL).respond(200, json=geometry)
    return lr, gr


def collector(client, redis):
    return make_collector(client, redis, clock=lambda: NOW)


# --- geometry parsing ------------------------------------------------------------


def test_parse_geometry_tracks_and_cone():
    g = parse_geometry(GEOMETRY, advisory=datetime(2026, 10, 25, 18, tzinfo=UTC))
    past, forecast, cone = g.past, g.forecast, g.cone
    assert len(past) == 38 and len(forecast) == 2
    assert past[0] == [161.2, 9.6, ep(datetime(2026, 10, 14, 12, tzinfo=UTC)), None]
    assert past[-1] == [127.4, 31.2, ep(datetime(2026, 10, 25, 18, tzinfo=UTC)), None]
    assert forecast == [
        [130.5, 31.9, ep(datetime(2026, 10, 26, 6, tzinfo=UTC)), None],
        [135.0, 32.6, ep(datetime(2026, 10, 26, 18, tzinfo=UTC)), None],
    ]
    assert [p[2] for p in past] == sorted(p[2] for p in past)
    assert 4 <= len(cone) <= CONE_MAX_POINTS
    assert cone[0] == cone[-1] == [127.4, 30.95]
    assert all(len(p) == 2 for p in cone)


def test_parse_geometry_falls_back_to_track_lines():
    lines_only = {
        "type": "FeatureCollection",
        "features": [
            f for f in GEOMETRY["features"]
            if f["properties"]["Class"].startswith("Line_")
        ],
    }  # fmt: skip
    g = parse_geometry(lines_only, advisory=None)
    # 37 past segments chain old -> new into 38 points (no times on lines)
    assert len(g.past) == 38
    assert g.past[0] == [161.2, 9.6, None, None]
    assert g.past[-1] == [127.4, 31.2, None, None]
    assert g.forecast == [
        [127.4, 31.2, None, None],
        [130.5, 31.9, None, None],
        [135.0, 32.6, None, None],
    ]
    assert g.cone is None


def test_parse_geometry_empty_or_junk():
    for junk in (None, {}, {"features": "x"}, {"features": [{"properties": None}]}):
        g = parse_geometry(junk, advisory=None)
        assert (g.past, g.forecast, g.cone) == ([], [], None)


def test_simplify_ring_caps_points_and_stays_closed():
    ring = [[i / 10, (i % 7) / 10] for i in range(1000)] + [[0.0, 0.0]]
    out = simplify_ring(ring)
    assert len(out) <= CONE_MAX_POINTS
    assert out[0] == out[-1] == [0.0, 0.0]
    short = [[0, 0], [1, 0], [1, 1], [0, 0]]
    assert simplify_ring(short) == [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]


# --- the collector ---------------------------------------------------------------


def test_registered():
    assert "gdacs" in REGISTRY


@respx.mock
async def test_204_is_a_successful_empty_poll():
    lr, gr = mock(list_status=204)
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        source, fetch, interval = collector(c, redis)
        assert source == "gdacs" and interval() == GDACS_INTERVAL_S == 900
        assert await fetch() == []
    req = lr.calls.last.request
    assert req.headers["user-agent"] == USER_AGENT
    assert req.url.params["eventlist"] == "TC"
    assert req.url.params["fromdate"] == "2026-10-15"
    assert req.url.params["todate"] == "2026-10-25"
    assert gr.call_count == 0


@respx.mock
async def test_only_current_events_are_emitted():
    _, gr = mock(eventlist(current=()))
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = collector(c, redis)
        assert await fetch() == []  # 5 past events, none current
    assert gr.call_count == 0


@respx.mock
async def test_current_storm_event_from_list_and_geometry():
    _, gr = mock(eventlist())
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = collector(c, redis)
        events = await fetch()
    assert len(events) == 1
    e = events[0]
    assert (e.kind, e.source, e.entity_id) == ("storm", "gdacs", CHAMPI)
    assert (e.lon, e.lat) == (127.4, 31.2)
    assert e.observed_at == datetime(2026, 10, 25, 18, tzinfo=UTC)
    assert e.received_at == NOW
    a = e.attrs
    assert a["name"] == "CHAMPI-26"
    assert a["alert"] == "Red"
    assert a["wind_kmh"] == 296.3
    assert a["category"] == "Tropical Storm (maximum wind speed of 296 km/h)"
    assert a["countries"] == [
        "Philippines", "Guam", "Northern Mariana Islands", "Japan", "China", "South Korea",
    ]  # fmt: skip
    assert a["url"] == (
        "https://www.gdacs.org/report.aspx?eventid=1001338&episodeid=46&eventtype=TC"
    )
    assert a["episode"] == 46
    assert a["updated"] == "2026-10-26T22:00:19+00:00"
    assert len(a["past"]) == 38 and len(a["forecast"]) == 2
    assert 4 <= len(a["cone"]) <= CONE_MAX_POINTS
    assert "ended" not in a
    req = gr.calls.last.request
    assert req.url.params["eventtype"] == "TC"
    assert req.url.params["eventid"] == CHAMPI
    assert req.url.params["episodeid"] == "46"
    assert req.headers["user-agent"] == USER_AGENT
    json.dumps(a, allow_nan=False)  # the attrs survive the stream as plain JSON


@respx.mock
async def test_unchanged_datemodified_skips_geometry_and_emits_nothing():
    _, gr = mock(eventlist())
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = collector(c, redis)
        assert len(await fetch()) == 1
        assert await fetch() == []
        assert gr.call_count == 1
        respx.get(EVENTLIST_URL).respond(
            200, json=eventlist(modified="2026-10-27T04:00:00")
        )
        again = await fetch()
    assert gr.call_count == 2
    assert [e.attrs["updated"] for e in again] == ["2026-10-27T04:00:00+00:00"]


@respx.mock
async def test_storm_no_longer_current_gets_an_ended_event():
    mock(eventlist())
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = collector(c, redis)
        [live] = await fetch()
        respx.get(EVENTLIST_URL).respond(200, json=eventlist(current=()))
        assert await fetch() == []  # absent once: maybe a glitch, wait
        [ended] = await fetch()  # absent twice in a row: it has ended
        assert await fetch() == []  # said once
        assert await redis.hgetall("gdacs:storms") == {}
    assert ended.entity_id == CHAMPI and ended.kind == "storm"
    assert (ended.lon, ended.lat) == (live.lon, live.lat)
    assert ended.attrs["ended"] is True
    assert ended.attrs["name"] == "CHAMPI-26"
    # Stamped with the last GDACS update, so a later record at that update or
    # newer can still replace it.
    assert ended.attrs["updated"] == "2026-10-26T22:00:19+00:00"


@respx.mock
async def test_204_ends_every_current_storm():
    mock(eventlist())
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = collector(c, redis)
        await fetch()
        respx.get(EVENTLIST_URL).respond(204)
        assert await fetch() == []
        [ended] = await fetch()
    assert ended.attrs["ended"] is True


@respx.mock
async def test_geometry_failure_is_upstream_and_retried():
    _, gr = mock(eventlist())
    gr.respond(503)
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = collector(c, redis)
        with pytest.raises(UpstreamError, match="503"):
            await fetch()
        gr.respond(200, json=GEOMETRY)
        assert len(await fetch()) == 1  # nothing was remembered from the failed poll


@respx.mock
async def test_geometry_without_tracks_falls_back_to_event_point():
    mock(eventlist(), geometry={"type": "FeatureCollection", "features": []})
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = collector(c, redis)
        [e] = await fetch()
    assert (e.lon, e.lat) == (127.4, 31.2)  # the event list point
    assert e.observed_at == datetime(2026, 10, 25, 18, tzinfo=UTC)  # todate
    assert (e.attrs["past"], e.attrs["forecast"], e.attrs["cone"]) == ([], [], None)


@respx.mock
@pytest.mark.parametrize("status", [500, 429])
async def test_eventlist_http_error_is_upstream(status):
    respx.get(EVENTLIST_URL).respond(status)
    async with httpx.AsyncClient() as c:
        _, fetch, _ = collector(c, fakeredis.aioredis.FakeRedis())
        with pytest.raises(UpstreamError, match=str(status)):
            await fetch()


@respx.mock
async def test_eventlist_bad_body_and_timeout_are_upstream():
    route = respx.get(EVENTLIST_URL).respond(200, text="<html>oops")
    async with httpx.AsyncClient() as c:
        _, fetch, _ = collector(c, fakeredis.aioredis.FakeRedis())
        with pytest.raises(UpstreamError):
            await fetch()
        route.mock(side_effect=httpx.ReadTimeout("slow"))
        with pytest.raises(UpstreamError, match="ReadTimeout"):
            await fetch()


@respx.mock
async def test_unreadable_state_entry_is_treated_as_unknown():
    _, gr = mock(eventlist())
    redis = fakeredis.aioredis.FakeRedis()
    await redis.hset("gdacs:storms", CHAMPI, "{not json")
    async with httpx.AsyncClient() as c:
        _, fetch, _ = collector(c, redis)
        assert len(await fetch()) == 1
    assert gr.call_count == 1


@respx.mock
async def test_one_missing_list_is_a_glitch_not_an_end():
    _, gr = mock(eventlist())
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = collector(c, redis)
        assert len(await fetch()) == 1
        respx.get(EVENTLIST_URL).respond(204)
        assert await fetch() == []  # no ended
        respx.get(EVENTLIST_URL).respond(200, json=eventlist())  # same datemodified
        assert await fetch() == []  # nothing changed: no event, no geometry call
        assert CHAMPI.encode() in await redis.hgetall("gdacs:storms")
        # the absence count was reset: one more missing poll still ends nothing
        respx.get(EVENTLIST_URL).respond(204)
        assert await fetch() == []
    assert gr.call_count == 1
