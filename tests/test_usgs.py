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
