"""Replay without a database: row parity with live, and the /state deadline."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient

from api import replay
from api.live_state import live_row
from api.main import create_app
from api.replay import ATTR_KEYS, MOVERS, mover_rows
from shared.events import Event

T = datetime(2026, 12, 13, 12, 0, 0, 123456, tzinfo=UTC)

# Edge cases each builder handles: odd types, NaN, missing values, extra keys.
ATTRS = [
    {"callsign": " TST1 ", "on_ground": True, "squawk": "7700"},
    {"callsign": "", "on_ground": 0},
    {"callsign": 123},
    {},
    {"name": "ARCTIC ", "type": 71, "flag": "FI", "class": "A", "length": 180.0},
    {"name": None, "type": True, "flag": 5},
    {"type": "71"},
    {"type": 30, "name": "  "},
    {
        "name": "CHAMPI-26",
        "alert": "Red",
        "wind_kmh": 296.33,
        "past": [],
        "updated": "x",
    },
    {"wind_kmh": float("inf"), "alert": ""},
    {"wind_kmh": True},
]
NUMS = [
    (1000.0, 230.04, 45.06),
    (None, None, None),
    (float("nan"), float("inf"), -0.0),
]


def record(e: Event, kind: str) -> tuple:
    """What the replay SQL returns: `_cols` order, attrs trimmed to ATTR_KEYS
    by jsonb_build_object (missing keys become null), as JSON text."""
    trimmed = {k: e.attrs.get(k) for k in ATTR_KEYS[kind]}
    attrs = json.dumps(trimmed)
    return (
        e.entity_id, e.observed_at, e.lon, e.lat, e.alt_m, e.speed_ms, e.heading_deg, attrs,
    )  # fmt: skip


def event(kind: str, eid: str, nums: tuple, attrs: dict[str, Any]) -> Event:
    alt, spd, hdg = nums
    return Event(
        source="adsbfi", kind=kind, entity_id=eid, observed_at=T, received_at=T,  # type: ignore[arg-type]
        lon=-179.123456, lat=89.987654, alt_m=alt, speed_ms=spd, heading_deg=hdg,
        attrs=attrs,
    )  # fmt: skip


@pytest.mark.parametrize("kind", MOVERS)
def test_mover_rows_equal_live_rows(kind):
    events = [
        event(kind, f"e{i}{j}", nums, attrs)
        for i, attrs in enumerate(ATTRS)
        for j, nums in enumerate(NUMS)
    ]
    got = mover_rows(kind, [record(e, kind) for e in events])
    want = [live_row(e) for e in events]
    assert json.dumps(got) == json.dumps(want)  # NaN-safe, type-exact comparison


class SlowDb:
    """Each query takes 0.1 s and returns nothing."""

    def __init__(self) -> None:
        self.calls = 0

    async def fetch(self, sql: str, *args: Any, **kw: Any) -> list[Any]:
        self.calls += 1
        await asyncio.sleep(0.1)
        return []


def test_state_deadline_covers_the_whole_request(monkeypatch):
    # Five queries of 0.1 s each: every one fits a 0.25 s budget, all together don't.
    monkeypatch.setattr(replay, "STATE_TIMEOUT_S", 0.25)
    app = create_app(tail=False, seed=False, redis_url="redis://localhost:6379/15")
    app.state.db = db = SlowDb()
    with TestClient(app) as c:
        res = c.get("/api/replay/state", params={"at": time.time()})
    assert res.status_code == 503 and db.calls < 5
    monkeypatch.setattr(replay, "STATE_TIMEOUT_S", 2.0)
    with TestClient(app) as c:
        body = c.get("/api/replay/state", params={"at": time.time()}).json()
    assert all(layer["rows"] == [] for layer in body["layers"].values())


class CountingDb(SlowDb):
    """SlowDb that records the most queries in flight at once."""

    def __init__(self) -> None:
        super().__init__()
        self.in_flight = self.peak = 0

    async def fetch(self, sql: str, *args: Any, **kw: Any) -> list[Any]:
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            return await super().fetch(sql, *args, **kw)
        finally:
            self.in_flight -= 1


async def test_replay_requests_run_one_at_a_time():
    app = create_app(tail=False, seed=False, redis_url="redis://localhost:6379/15")
    app.state.db = db = CountingDb()
    transport = httpx.ASGITransport(
        app=app
    )  # no lifespan: the semaphore is made lazily
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        now = time.time()
        res = await asyncio.gather(
            c.get("/api/replay/positions", params={"kind": "vessel", "from": now - 60, "to": now}),
            c.get("/api/replay/positions", params={"kind": "storm", "from": now - 60, "to": now}),
            c.get("/api/replay/state", params={"at": now}),
        )  # fmt: skip
    assert [r.status_code for r in res] == [200, 200, 200]
    assert db.calls == 7 and db.peak == 1


def test_each_startup_makes_a_fresh_semaphore():
    app = create_app(tail=False, seed=False, redis_url="redis://localhost:6379/15")
    with TestClient(app):
        first = app.state.replay_slots
    with TestClient(app):
        assert app.state.replay_slots is not first


class GateDb:
    """Every query waits until `open` is set."""

    def __init__(self) -> None:
        self.open = asyncio.Event()
        self.calls = 0

    async def fetch(self, sql: str, *args: Any, **kw: Any) -> list[Any]:
        self.calls += 1
        await self.open.wait()
        return []


def _gated_client() -> tuple[httpx.AsyncClient, GateDb]:
    app = create_app(tail=False, seed=False, redis_url="redis://localhost:6379/15")
    app.state.db = db = GateDb()
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://t"), db


def _vessels(c: httpx.AsyncClient, now: float):
    return c.get(
        "/api/replay/positions", params={"kind": "vessel", "from": now - 60, "to": now}
    )


async def test_slot_wait_times_out_with_503_and_retry_after(monkeypatch):
    monkeypatch.setattr(replay, "SLOT_WAIT_S", 0.2)
    c, db = _gated_client()
    async with c:
        now = time.time()
        holder = asyncio.create_task(_vessels(c, now))
        await asyncio.sleep(0.05)  # the holder has the slot, its query is stuck
        t0 = time.monotonic()
        res = await c.get("/api/replay/state", params={"at": now})
        waited = time.monotonic() - t0
        assert res.status_code == 503
        assert res.headers["retry-after"] == "2"
        assert 0.15 <= waited < 2
        db.open.set()
        assert (await holder).status_code == 200
        # The slot and the waiter count are free again.
        assert (await c.get("/api/replay/state", params={"at": now})).status_code == 200
    assert db.calls == 1 + 5  # the timed-out request never queried


async def test_waiters_beyond_the_cap_get_503_at_once(monkeypatch):
    monkeypatch.setattr(replay, "MAX_WAITERS", 2)
    monkeypatch.setattr(replay, "SLOT_WAIT_S", 30.0)
    c, db = _gated_client()
    async with c:
        now = time.time()
        holder = asyncio.create_task(_vessels(c, now))
        await asyncio.sleep(0.05)
        waiters = [asyncio.create_task(_vessels(c, now)) for _ in range(2)]
        await asyncio.sleep(0.05)
        t0 = time.monotonic()
        extra = await _vessels(c, now)
        assert extra.status_code == 503 and extra.headers["retry-after"] == "2"
        assert time.monotonic() - t0 < 1  # rejected without waiting
        db.open.set()
        done = await asyncio.gather(holder, *waiters)
    assert [r.status_code for r in done] == [200, 200, 200]
    assert db.calls == 3


def test_default_slot_limits():
    assert replay.SLOT_WAIT_S == 5.0 and replay.MAX_WAITERS == 8
