"""End to end: collectors -> Redis Streams -> writer -> Postgres, and streams -> API -> /ws.

Everything runs in-process against the dev stack (Redis, Postgres); the feeds are
respx-served fixtures, so nothing here touches adsb.fi or USGS. Also covers
scripts/gap_report.py against seeded `fetches` rows.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import asyncpg
import httpx
import pytest
import pytest_asyncio
import redis.asyncio as aioredis
import respx
from starlette.testclient import TestClient

from api.main import create_app
from collectors.__main__ import REGISTRY
from collectors.adsbfi import ADSBFI_URL
from collectors.runtime import run_polling
from collectors.usgs import USGS_URL
from scripts import gap_report
from shared.streams import FetchRecord
from writer.main import Writer
from writer.migrate import migrate
from writer.store import store_fetches

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).parent / "fixtures"
ADMIN_URL = os.environ.get(
    "DATABASE_URL", "postgresql://living:living@localhost:5432/living"
)
# Flushed by this test, so never the dev default (db 0).
REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")


@pytest_asyncio.fixture
async def db_url():
    name = f"living_test_{uuid.uuid4().hex[:8]}"
    admin = await asyncpg.connect(ADMIN_URL)
    await admin.execute(f'CREATE DATABASE "{name}"')
    base = ADMIN_URL.rsplit("/", 1)[0]
    c = await asyncpg.connect(f"{base}/{name}")
    await migrate(c)
    await c.close()
    try:
        yield f"{base}/{name}"
    finally:
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        await admin.close()


@pytest_asyncio.fixture
async def redis():
    r = aioredis.from_url(REDIS_URL)
    await r.flushdb()
    yield r
    await r.flushdb()
    await r.aclose()


def _fresh_adsbfi() -> tuple[dict, int]:
    """The adsb.fi fixture re-stamped to now, so the live view doesn't expire it."""
    doc = json.loads((FIXTURES / "adsbfi_point.json").read_text())
    doc["now"] = int(time.time() * 1000)
    on_map = [
        a for a in doc["ac"] if a.get("lat") is not None and a.get("lon") is not None
    ]
    return doc, len(on_map)


def _fresh_usgs() -> dict:
    """The USGS fixture re-stamped to the last hour, so quakes are inside the 24 h view."""
    doc = json.loads((FIXTURES / "usgs_all_hour.json").read_text())
    now_ms = int(time.time() * 1000)
    for i, feat in enumerate(doc["features"]):
        feat["properties"]["time"] = now_ms - (i + 1) * 60_000
        feat["properties"]["updated"] = now_ms - i * 30_000
    return doc


def _ws_snapshot(client: TestClient) -> dict:
    with client.websocket_connect("/ws") as ws:
        return ws.receive_json()


async def test_collectors_to_db_and_websocket(db_url, redis):
    adsb_doc, n_planes = _fresh_adsbfi()
    usgs_doc = _fresh_usgs()
    n_quakes = len(usgs_doc["features"])
    plane_ids = {
        a["hex"].lower()
        for a in adsb_doc["ac"]
        if a.get("lat") is not None and a.get("lon") is not None
    }
    quake_ids = {f["id"] for f in usgs_doc["features"]}

    pool = await asyncpg.create_pool(db_url, min_size=1, max_size=3)
    stop = asyncio.Event()
    collector_stop = asyncio.Event()
    app = create_app(
        tail=True,
        seed=False,
        database_url=db_url,
        redis_url=REDIS_URL,
        delta_interval=0.5,
    )
    try:
        # The API starts first so its tail picks up everything the collectors publish.
        with TestClient(app) as client, respx.mock(assert_all_called=False) as mock:
            mock.get(USGS_URL).respond(json=usgs_doc)
            mock.get(url__regex=re.escape(ADSBFI_URL.split("{")[0]) + r".*").respond(
                json=adsb_doc
            )

            writer = Writer(redis, pool)
            writer_task = asyncio.create_task(writer.run(stop))
            async with httpx.AsyncClient() as http:
                collectors = []
                for name in ("usgs", "adsbfi"):
                    source, fetch, _ = REGISTRY[name](http, redis)
                    collectors.append(
                        asyncio.create_task(
                            run_polling(
                                source=source,
                                fetch=fetch,
                                interval=lambda: 0.05,
                                redis=redis,
                                stop=collector_stop,
                            )
                        )
                    )
                await asyncio.sleep(1.5)
                collector_stop.set()
                await asyncio.gather(*collectors)

            # Let the writer drain, then stop it.
            deadline = time.monotonic() + 10
            async with pool.acquire() as c:
                while time.monotonic() < deadline:
                    n_pos = await c.fetchval(
                        "SELECT count(DISTINCT entity_id) FROM positions"
                    )
                    n_eq = await c.fetchval("SELECT count(*) FROM earthquakes")
                    n_f = await c.fetchval(
                        "SELECT count(DISTINCT source) FROM fetches WHERE ok"
                    )
                    if n_pos >= n_planes and n_eq >= n_quakes and n_f == 2:
                        break
                    await asyncio.sleep(0.2)
            stop.set()
            await writer_task

            # The websocket sends a snapshot on connect; allow the tail up to 10 s to apply.
            snap: dict = {}
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                snap = await asyncio.to_thread(_ws_snapshot, client)
                got = {k: {r[0] for r in v["rows"]} for k, v in snap["layers"].items()}
                if plane_ids <= got["aircraft"] and quake_ids <= got["earthquake"]:
                    break
                await asyncio.sleep(0.2)

        async with pool.acquire() as c:
            pos_ids = {
                r["entity_id"]
                for r in await c.fetch("SELECT DISTINCT entity_id FROM positions")
            }
            eq_ids = {
                r["id"] if "id" in r else r["entity_id"]
                for r in await c.fetch("SELECT * FROM earthquakes")
            }
            fetch_sources = {
                r["source"]
                for r in await c.fetch("SELECT DISTINCT source FROM fetches WHERE ok")
            }
    finally:
        stop.set()
        await pool.close()

    assert snap["t"] == "snapshot"
    assert {r[0] for r in snap["layers"]["aircraft"]["rows"]} >= plane_ids
    assert {r[0] for r in snap["layers"]["earthquake"]["rows"]} >= quake_ids
    assert snap["layers"]["aircraft"]["fields"][:3] == ["id", "lon", "lat"]
    # v2 kinds are in the snapshot even before their feeds have produced anything.
    for kind in ("vessel", "fire", "storm"):
        assert snap["layers"][kind]["fields"][:3] == ["id", "lon", "lat"], kind
        assert isinstance(snap["layers"][kind]["rows"], list)
    assert pos_ids >= plane_ids
    assert eq_ids >= quake_ids
    assert fetch_sources == {"usgs", "adsbfi"}


# --- gap report -----------------------------------------------------------------

T0 = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)


def _rec(source: str, minutes: float, ok: bool, cause: str = "ok") -> FetchRecord:
    return FetchRecord(
        source=source, at=T0 + timedelta(minutes=minutes), ok=ok, cause=cause,  # type: ignore[arg-type]
        detail="" if ok else "x", n_events=1 if ok else 0, duration_ms=10, lag_s=None,
    )  # fmt: skip


async def _seed_fetches(url: str, records: list[FetchRecord]) -> None:
    c = await asyncpg.connect(url)
    try:
        await store_fetches(c, records)
    finally:
        await c.close()


def _run_main(monkeypatch, url: str, since: datetime, until: datetime, *sources: str):
    monkeypatch.setenv("DATABASE_URL", url)
    extra = [a for s in sources for a in ("--source", s)]
    return gap_report.main(
        ["--since", since.isoformat(), "--until", until.isoformat(), *extra]
    )


async def test_gap_report_upstream_gap_exits_zero(db_url, monkeypatch, capsys):
    await _seed_fetches(db_url, [
        _rec("usgs", 0, True),
        _rec("usgs", 3, False, "upstream"),
        _rec("usgs", 6, False, "upstream"),
        _rec("usgs", 9, False, "upstream"),
        _rec("usgs", 11, True),
    ])  # fmt: skip
    code = await asyncio.to_thread(
        _run_main, monkeypatch, db_url, T0, T0 + timedelta(minutes=11), "usgs"
    )
    out = capsys.readouterr().out
    assert code == 0
    row = out.strip().splitlines()[-1].split()
    assert row[:2] == ["usgs", "upstream"]


async def test_gap_report_silent_gap_is_internal_and_exits_one(
    db_url, monkeypatch, capsys
):
    await _seed_fetches(db_url, [_rec("usgs", 0, True), _rec("usgs", 12, True)])
    code = await asyncio.to_thread(
        _run_main, monkeypatch, db_url, T0, T0 + timedelta(minutes=12), "usgs"
    )
    out = capsys.readouterr().out
    assert code == 1
    assert out.strip().splitlines()[-1].split()[:2] == ["usgs", "internal"]


async def test_gap_report_empty_table_is_internal_for_expected_sources(
    db_url, monkeypatch, capsys
):
    code = await asyncio.to_thread(
        _run_main, monkeypatch, db_url, T0, T0 + timedelta(hours=1)
    )
    out = capsys.readouterr().out
    assert code == 1
    assert "usgs" in out and "adsbfi" in out


def test_gap_report_prints_utc(monkeypatch, capsys):
    monkeypatch.setattr(gap_report, "report", lambda *a, **k: _empty())
    gap_report.main(
        ["--since", "2026-12-20T02:00:00+02:00", "--until", "2026-12-20T03:00:00+02:00"]
    )
    assert (
        "2026-12-20T00:00:00+00:00 .. 2026-12-20T01:00:00+00:00"
        in capsys.readouterr().out
    )


async def _empty():
    return []
