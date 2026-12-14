"""Anomaly and port endpoints against the dev Postgres (seeded rows, throwaway database)."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio
from starlette.testclient import TestClient

from api.main import create_app
from shared.ports import load_major_ports
from writer.migrate import migrate

pytestmark = pytest.mark.integration

ADMIN_URL = os.environ.get(
    "DATABASE_URL", "postgresql://living:living@localhost:5432/living"
)
REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
NOW = datetime.now(UTC).replace(microsecond=0)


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


async def run(db_url: str, sql: str, *rows: tuple) -> None:
    c = await asyncpg.connect(db_url)
    try:
        await c.executemany(sql, rows)
    finally:
        await c.close()


_INSERT = """INSERT INTO anomalies (id, type, entity_kind, entity_id, label, started_at, updated_at,
                                    ended_at, lon, lat, details)
             VALUES ($1, 'circling', 'aircraft', $2, $2, $3, $3, $4, 1, 2, '{}')"""


def arow(id_: str, started_h: float, ended_h: float | None = None) -> tuple:
    ended = None if ended_h is None else NOW - timedelta(hours=ended_h)
    return id_, id_, NOW - timedelta(hours=started_h), ended


def client(db_url: str) -> TestClient:
    app = create_app(tail=False, seed=False, database_url=db_url, redis_url=REDIS_URL)
    return TestClient(app)


async def test_ended_window_and_active_first(db_url):
    await run(
        db_url, _INSERT, arow("old", 10, 7), arow("recent", 9, 5), arow("live-1", 1)
    )
    with client(db_url) as c:
        ids = [a["id"] for a in c.get("/api/anomalies").json()["anomalies"]]
    assert ids == ["live-1", "recent"]  # ended 7 h ago is out; active first


async def test_cap_at_200_with_exact_total(db_url):
    rows = [
        (f"c{i}:{i}", f"s{i}", NOW - timedelta(minutes=i), None) for i in range(250)
    ]
    await run(db_url, _INSERT, *rows)
    with client(db_url) as c:
        body = c.get("/api/anomalies").json()
    assert len(body["anomalies"]) == 200
    assert body["active"] == {"total": 250, "by_type": {"circling": 250}}
    starts = [a["started_at"] for a in body["anomalies"]]
    assert starts == sorted(starts, reverse=True)


_COUNT = "INSERT INTO port_counts (port, at, n) VALUES ($1, $2, $3)"


async def test_ports_baseline_learning_and_history(db_url):
    rows = []
    # NLRTM: 80 h of hourly counts; 20 normally, 50 in the latest hour
    for h in range(80, 0, -1):
        rows.append(("NLRTM", NOW - timedelta(hours=h), 20))
    rows.append(("NLRTM", NOW - timedelta(minutes=1), 50))
    # BEANR: 80 h at 20, latest 21: normal
    for h in range(80, 0, -1):
        rows.append(("BEANR", NOW - timedelta(hours=h), 20))
    rows.append(("BEANR", NOW - timedelta(minutes=1), 21))
    # SGSIN: only 10 h
    first = NOW - timedelta(hours=10)
    for h in range(10, 0, -1):
        rows.append(("SGSIN", NOW - timedelta(hours=h), 5))
    await run(db_url, _COUNT, *rows)
    with client(db_url) as c:
        body = c.get("/api/ports").json()
        by = {p["code"]: p for p in body["ports"]}
        detail = c.get("/api/ports/NLRTM").json()
        missing = c.get("/api/ports/XXXXX")
        anomalies = c.get("/api/anomalies").json()
    assert len(body["ports"]) == len(load_major_ports())
    nl = by["NLRTM"]
    assert nl["baseline"] == 20 and nl["n"] == 50 and nl["status"] == "busy"
    assert by["BEANR"]["status"] == "normal" and by["BEANR"]["baseline"] == 20
    sg = by["SGSIN"]
    assert sg["status"] == "learning"
    assert sg["ready_at"] == pytest.approx(
        (first + timedelta(hours=72)).timestamp(), abs=1
    )
    other = next(p for p in body["ports"] if p["n"] is None)
    assert other["status"] == "learning" and other["ready_at"] is None
    # history: last 24 h only, oldest first
    ats = [t for t, _ in detail["history"]]
    assert ats == sorted(ats) and 23 <= len(ats) <= 25
    assert min(ats) > (NOW - timedelta(hours=24, minutes=1)).timestamp()
    assert detail["history"][-1][1] == 50
    assert missing.status_code == 404
    # summary on /api/anomalies: every port but NLRTM and BEANR still learning; latest ready_at is SGSIN's
    assert anomalies["ports"]["total"] == len(load_major_ports())
    assert anomalies["ports"]["learning"] == len(load_major_ports()) - 2
    assert anomalies["ports"]["ready_at"] == sg["ready_at"]
