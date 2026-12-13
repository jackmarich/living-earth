from datetime import UTC, datetime
from pathlib import Path

import fakeredis.aioredis
import httpx
import pytest
import respx

from collectors.__main__ import REGISTRY
from collectors.firms import (
    FIRMS_INTERVAL_S,
    URLS,
    USER_AGENT,
    detection_key,
    make_collector,
    parse_csv,
)
from collectors.runtime import UpstreamError

FIXTURE = (
    Path(__file__).parent / "fixtures" / "firms_j2_viirs_24h_head.csv"
).read_text()
HEADER = FIXTURE.splitlines()[0]
NOW = datetime(2026, 12, 13, 12, tzinfo=UTC)
J1, J2 = URLS


def csv(*rows: str) -> str:
    return "\n".join([HEADER, *rows]) + "\n"


def j1_row(lat="-12.34567", lon="130.5", t="1342", conf="nominal", frp="5.2", dn="D"):
    return (
        f"{lat},{lon},330.1,0.39,0.36,2026-12-13,{t},N20,{conf},2.0NRT,290.0,{frp},{dn}"
    )


J1_BODY = csv(
    j1_row(), j1_row(lat="-12.4", t="1343", conf="high", frp="40.0"), j1_row(conf="low")
)


# --- parsing ---------------------------------------------------------------------


def test_parse_fixture_drops_low_confidence():
    events = parse_csv(FIXTURE, NOW)
    assert len(events) == 396  # 399 rows, 3 of them low confidence
    e = events[0]
    assert (e.kind, e.source) == ("fire", "firms")
    assert e.entity_id == "N21|2026-12-120015|19.40108|-155.28175"
    assert e.observed_at == datetime(2026, 12, 12, 0, 15, tzinfo=UTC)
    assert e.received_at == NOW
    assert (e.lon, e.lat) == (-155.28175, 19.40108)
    assert e.attrs == {
        "frp": 14.46, "bright_ti4": 331.35, "confidence": "nominal", "satellite": "N21",
        "daynight": "D",
    }  # fmt: skip
    assert {x.attrs["confidence"] for x in events} == {"nominal", "high"}
    assert len({x.entity_id for x in events}) == len(events)


def test_detection_key_format():
    assert (
        detection_key("N20", "2026-12-13", "0042", -1.5, 30.123456)
        == "N20|2026-12-130042|-1.50000|30.12346"
    )


@pytest.mark.parametrize(
    "row",
    [
        j1_row(lat="x"),
        j1_row(lat="91"),
        j1_row(lon="-181"),
        j1_row(lat="nan"),
        j1_row(t="2460"),
        j1_row(t="ab"),
        j1_row(conf="weird"),
        "1,2,3",
    ],
)
def test_parse_skips_malformed_rows(row):
    assert parse_csv(csv(row, j1_row()), NOW)[0].attrs["satellite"] == "N20"
    assert len(parse_csv(csv(row, j1_row()), NOW)) == 1


def test_parse_short_confidence_and_time_and_missing_frp():
    events = parse_csv(
        csv(
            j1_row(conf="h", t="5", frp=""), j1_row(conf="l"), j1_row(conf="n", lat="1")
        ),
        NOW,
    )
    assert [e.attrs["confidence"] for e in events] == ["high", "nominal"]
    assert events[0].observed_at == datetime(2026, 12, 13, 0, 5, tzinfo=UTC)
    assert events[0].entity_id.split("|")[1] == "2026-12-130005"
    assert events[0].attrs["frp"] is None


def test_parse_missing_column_raises():
    with pytest.raises(ValueError):
        parse_csv("latitude,longitude\n1,2\n", NOW)
    with pytest.raises(ValueError):
        parse_csv("", NOW)


# --- the collector ---------------------------------------------------------------


def routes(j1=J1_BODY, j2=FIXTURE, j1_headers=None, j2_headers=None):
    r1 = respx.get(J1).respond(200, text=j1, headers=j1_headers or {})
    r2 = respx.get(J2).respond(200, text=j2, headers=j2_headers or {})
    return r1, r2


@respx.mock
async def test_first_poll_emits_all_then_dedupes():
    r1, _ = routes()
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        source, fetch, interval = make_collector(c, redis)
        assert source == "firms" and interval() == FIRMS_INTERVAL_S == 900
        first = await fetch()
        assert len(first) == 2 + 396
        assert await fetch() == []  # same files again: nothing new
        # a new detection appears in the J1 file
        respx.get(J1).respond(200, text=J1_BODY + j1_row(lat="-13", t="1500") + "\n")
        new = await fetch()
    assert [e.entity_id for e in new] == ["N20|2026-12-131500|-13.00000|130.50000"]
    assert r1.calls.last.request.headers["user-agent"] == USER_AGENT


@respx.mock
async def test_seen_sets_expire():
    routes()
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = make_collector(c, redis)
        await fetch()
    keys = sorted(k.decode() for k in await redis.keys("firms:seen:*"))
    assert keys == ["firms:seen:2026-12-12", "firms:seen:2026-12-13"]
    for k in keys:
        assert await redis.ttl(k) > 0
    assert await redis.scard("firms:seen:2026-12-13") == 2


@respx.mock
async def test_conditional_get_and_304():
    headers = {"ETag": '"abc"', "Last-Modified": "Sun, 13 Dec 2026 20:40:23 GMT"}
    r1, r2 = routes(j1_headers=headers)
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = make_collector(c, redis)
        assert len(await fetch()) == 398
        first_req = r1.calls.last.request
        assert "if-none-match" not in first_req.headers
        r1.respond(304)
        assert await fetch() == []
    req = r1.calls.last.request
    assert req.headers["if-none-match"] == '"abc"'
    assert req.headers["if-modified-since"] == "Sun, 13 Dec 2026 20:40:23 GMT"
    assert "if-none-match" not in r2.calls.last.request.headers  # J2 sent no validators


@respx.mock
async def test_unchanged_etag_on_200_is_not_parsed():
    # FIRMS ignores conditional requests today (answers 200), so compare the ETag ourselves.
    headers = {"ETag": '"abc"'}
    r1, _ = routes(j1_headers=headers)
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = make_collector(c, redis)
        await fetch()
        r1.respond(200, text="garbage that would not parse", headers=headers)
        assert await fetch() == []


@respx.mock
async def test_upstream_failure_loses_nothing():
    respx.get(J1).respond(200, text=J1_BODY, headers={"ETag": '"v1"'})
    r2 = respx.get(J2).respond(503)
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, _ = make_collector(c, redis)
        with pytest.raises(UpstreamError, match="503"):
            await fetch()
        assert await redis.keys("firms:seen:*") == []  # nothing marked seen
        r2.respond(200, text=FIXTURE)
        assert len(await fetch()) == 398  # J1's validators were not kept either


@respx.mock
@pytest.mark.parametrize(
    "side_effect", [httpx.ConnectTimeout("slow"), httpx.ReadError("reset")]
)
async def test_network_errors_are_upstream(side_effect):
    respx.get(J1).mock(side_effect=side_effect)
    respx.get(J2).respond(200, text=FIXTURE)
    async with httpx.AsyncClient() as c:
        _, fetch, _ = make_collector(c, fakeredis.aioredis.FakeRedis())
        with pytest.raises(UpstreamError):
            await fetch()


@respx.mock
async def test_bad_header_is_upstream():
    routes(j1="<html>maintenance</html>")
    async with httpx.AsyncClient() as c:
        _, fetch, _ = make_collector(c, fakeredis.aioredis.FakeRedis())
        with pytest.raises(UpstreamError):
            await fetch()


@respx.mock
async def test_big_backlog_is_emitted_in_capped_polls():
    _, r2 = routes(j1_headers={"ETag": '"v1"'}, j2_headers={"ETag": '"v2"'})
    redis = fakeredis.aioredis.FakeRedis()
    async with httpx.AsyncClient() as c:
        _, fetch, interval = make_collector(c, redis, max_events=150)
        polls = []
        while True:
            polls.append(await fetch())
            if interval() == FIRMS_INTERVAL_S:
                break
            assert interval() < 120  # a backlog is drained quickly
        assert [len(p) for p in polls] == [150, 150, 98]
        assert len({e.entity_id for p in polls for e in p}) == 398
        calls = r2.call_count
        assert await fetch() == []
    # once drained, validators are kept: the unchanged J2 file is not re-parsed
    assert r2.call_count == calls + 1


def test_registered():
    assert "firms" in REGISTRY


def test_newest_first_walks_the_file_backwards():
    from collectors.firms import iter_detections

    fwd = parse_csv(FIXTURE, NOW)
    back = list(iter_detections(FIXTURE, NOW, newest_first=True))
    assert [e.entity_id for e in back] == [e.entity_id for e in reversed(fwd)]


@respx.mock
async def test_csv_error_is_upstream():
    routes(j1=csv(j1_row(), "1," + "x" * 200_000))  # over the csv field size limit
    async with httpx.AsyncClient() as c:
        _, fetch, _ = make_collector(c, fakeredis.aioredis.FakeRedis())
        with pytest.raises(UpstreamError):
            await fetch()


@respx.mock
async def test_failure_mid_backlog_falls_back_to_the_normal_interval():
    _, r2 = routes()
    async with httpx.AsyncClient() as c:
        _, fetch, interval = make_collector(
            c, fakeredis.aioredis.FakeRedis(), max_events=150
        )
        assert len(await fetch()) == 150
        assert interval() < 120  # backlog
        r2.respond(503)
        with pytest.raises(UpstreamError):
            await fetch()
        # a failing FIRMS is not re-downloaded every minute (run_polling backs off from here)
        assert interval() == FIRMS_INTERVAL_S
        r2.respond(200, text=FIXTURE)
        assert len(await fetch()) == 150  # the backlog resumes where it stopped
