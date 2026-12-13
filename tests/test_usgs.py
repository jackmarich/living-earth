import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx

from collectors.runtime import UpstreamError
from collectors.usgs import USGS_URL, fetch_usgs, parse_usgs

DOC = json.loads(
    (Path(__file__).parent / "fixtures" / "usgs_all_hour.json").read_text()
)
NOW = datetime(2026, 12, 12, tzinfo=UTC)


def test_parse_fixture_count():
    assert len(parse_usgs(DOC, NOW)) == len(DOC["features"])


def test_parse_fields():
    f = DOC["features"][0]
    e = parse_usgs(DOC, NOW)[0]
    lon, lat, depth = f["geometry"]["coordinates"]
    assert (e.source, e.kind) == ("usgs", "earthquake")
    assert e.entity_id == f["id"]
    assert (e.lon, e.lat) == (lon, lat)
    assert e.attrs["mag"] == f["properties"]["mag"]
    assert e.attrs["depth_km"] == depth
    assert e.observed_at == datetime.fromtimestamp(f["properties"]["time"] / 1000, UTC)
    assert e.received_at == NOW
    assert e.attrs["url"] == f["properties"]["url"]
    assert e.attrs["magType"] == f["properties"]["magType"]
    assert (
        e.attrs["updated"]
        == datetime.fromtimestamp(f["properties"]["updated"] / 1000, UTC).isoformat()
    )
    assert (e.alt_m, e.speed_ms, e.heading_deg) == (None, None, None)


def test_null_mag_kept():
    events = parse_usgs(DOC, NOW)
    assert any(e.attrs["mag"] is None for e in events)


@respx.mock
async def test_fetch_ok():
    respx.get(USGS_URL).respond(200, json=DOC)
    async with httpx.AsyncClient() as c:
        assert len(await fetch_usgs(c)) == len(DOC["features"])


@respx.mock
async def test_fetch_5xx_is_upstream():
    respx.get(USGS_URL).respond(503)
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError):
            await fetch_usgs(c)


@respx.mock
async def test_fetch_html_is_upstream():
    respx.get(USGS_URL).respond(
        200, text="<html>maintenance</html>", headers={"content-type": "text/html"}
    )
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError):
            await fetch_usgs(c)


@respx.mock
async def test_fetch_timeout_is_upstream():
    respx.get(USGS_URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError):
            await fetch_usgs(c)


def test_main_rejects_unknown_collector(capsys):
    from collectors.__main__ import main

    assert main(["nope"]) == 2
    assert "unknown collector" in capsys.readouterr().err


def test_main_runs_each_name_once(monkeypatch):
    import collectors.__main__ as m

    seen = []

    async def fake_run(names):
        seen.append(names)

    monkeypatch.setattr(m, "run", fake_run)
    assert m.main(["adsbfi", "usgs", "adsbfi"]) == 0
    assert seen == [["adsbfi", "usgs"]]


def _feat(**over):
    f = {
        "id": "us1",
        "properties": {"time": 1797138202002, "updated": 1797138300000, "mag": 4.2,
                       "place": "P", "url": "https://x", "magType": "mb"},
        "geometry": {"coordinates": [10.0, 20.0, 5.0]},
    }  # fmt: skip
    f.update(over)
    return f


@pytest.mark.parametrize(
    "bad",
    [
        "not a dict",
        {"properties": {"time": 1}, "geometry": {"coordinates": [1, 2]}},  # no id
        _feat(id=""),
        _feat(id=123),
        _feat(properties=None),
        _feat(properties={"time": "yesterday"}),
        _feat(properties={"time": 1e300}),  # OverflowError
        _feat(properties={"time": float("nan")}),
        _feat(properties={"time": 1797138202002, "updated": "x"}),
        _feat(geometry=None),
        _feat(geometry={"coordinates": [1.0]}),
        _feat(geometry={"coordinates": "1,2"}),
        _feat(geometry={"coordinates": ["a", 2.0]}),
        _feat(geometry={"coordinates": [200.0, 2.0]}),
        _feat(geometry={"coordinates": [2.0, -91.0]}),
    ],
)
def test_parse_skips_bad_feature_keeps_rest(bad):
    events = parse_usgs({"features": [bad, _feat(id="good")]}, NOW)
    assert [e.entity_id for e in events] == ["good"]


def test_parse_nulls_wrongly_typed_optional_fields():
    f = _feat(properties={"time": 1797138202002, "mag": "big", "place": 7,
                          "url": None, "magType": ["x"]},
              geometry={"coordinates": [1.0, 2.0, "deep"]})  # fmt: skip
    (e,) = parse_usgs({"features": [f]}, NOW)
    assert e.attrs == {
        "mag": None, "place": None, "depth_km": None, "url": None,
        "updated": None, "magType": None,
    }  # fmt: skip


@pytest.mark.parametrize("doc", [[], {"features": None}, {"nope": 1}, "x"])
def test_parse_bad_document_is_an_error(doc):
    with pytest.raises((TypeError, KeyError, ValueError)):
        parse_usgs(doc, NOW)


@respx.mock
@pytest.mark.parametrize("body", [[1, 2], {"features": "x"}, "null"])
async def test_fetch_malformed_document_is_upstream(body):
    if body == "null":
        respx.get(USGS_URL).respond(200, text="null")
    else:
        respx.get(USGS_URL).respond(200, json=body)
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError):
            await fetch_usgs(c)


@respx.mock
async def test_fetch_attribute_overflow_os_errors_are_upstream(monkeypatch):
    from collectors import usgs

    respx.get(USGS_URL).respond(200, json=DOC)
    async with httpx.AsyncClient() as c:
        for exc in (AttributeError("a"), OverflowError("o"), OSError("e")):

            def boom(doc, now, exc=exc):
                raise exc

            monkeypatch.setattr(usgs, "parse_usgs", boom)
            with pytest.raises(UpstreamError):
                await fetch_usgs(c)
