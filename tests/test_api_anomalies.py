"""/api/anomalies, /api/ports and the anomaly counts in /api/stats/now (fakes, no Docker)."""

from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import fakeredis.aioredis
import pytest
from starlette.testclient import TestClient

from api.main import create_app
from shared.ports import load_major_ports

DEAD_DB = "postgresql://nobody:x@127.0.0.1:1/none"
NOW = datetime.now(UTC)
TYPES = ["emergency", "circling", "dark_ship", "port_congestion"]
INTERVALS = {"emergency": 60, "circling": 120, "dark_ship": 300, "port_congestion": 900}


def arow(
    id_: str, type_: str, started_min: float, ended_min: float | None = None
) -> dict[str, Any]:
    return {
        "id": id_, "type": type_, "entity_kind": "aircraft", "entity_id": id_, "label": id_,
        "started_at": NOW - timedelta(minutes=started_min),
        "updated_at": NOW - timedelta(minutes=1),
        "ended_at": None if ended_min is None else NOW - timedelta(minutes=ended_min),
        "lon": 1.5, "lat": 2.5, "details": '{"k": 1}',
    }  # fmt: skip


class FakeDb:
    """Canned rows by statement; counts calls; can be down."""

    def __init__(
        self, rows: list[dict[str, Any]] | None = None, down: bool = False
    ) -> None:
        self.rows = rows or []
        self.down = down
        self.calls: list[str] = []
        self.baseline: list[dict[str, Any]] = []
        self.ports_down = False
        self.delay_s = 0.0

    async def fetch(self, sql: str, *args: Any, timeout: float = 3.0) -> list[Any]:
        self.calls.append(sql)
        if self.down:
            raise OSError("db down")
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if "GROUP BY type" in sql:
            by: dict[str, int] = {}
            for r in self.rows:
                if r["ended_at"] is None:
                    by[r["type"]] = by.get(r["type"], 0) + 1
            return [{"type": t, "n": n} for t, n in by.items()]
        if "FROM anomalies" in sql:
            return self.rows
        if "FROM port_counts" in sql and "GROUP BY port" in sql:
            if self.ports_down:
                raise OSError("port_counts unavailable")
            return self.baseline
        return []

    async def close(self) -> None:
        pass


class DownRedis:
    async def hgetall(self, *a: Any, **k: Any) -> Any:
        raise ConnectionError("redis down")

    async def aclose(self) -> None:
        pass


def health_mapping(age_s: dict[str, float | None]) -> dict[str, str]:
    m: dict[str, str] = {}
    for t, age in age_s.items():
        m[f"{t}.interval_s"] = str(INTERVALS[t])
        if age is not None:
            m[f"{t}.last_ok_at"] = (NOW - timedelta(seconds=age)).isoformat()
    return m


def make(db: Any, redis: Any = None, health: dict[str, str] | None = None):
    """(app, client); the caller enters the client with `with`, which also exits it."""
    app = create_app(tail=False, seed=False, database_url=DEAD_DB)
    app.state.db = db
    if redis is None:
        server = fakeredis.FakeServer()
        redis = fakeredis.aioredis.FakeRedis(server=server)
        if health:  # seed through a second connection to the same fake server
            seed = fakeredis.aioredis.FakeRedis(server=server)

            async def put() -> None:
                await seed.hset("health:analytics", mapping=health)
                await seed.aclose()

            asyncio.run(put())
    app.state.redis = redis
    return app, TestClient(app)


def fresh() -> dict[str, str]:
    return health_mapping({t: 5.0 for t in TYPES})


def test_anomalies_shape_and_order():
    rows = [
        arow("a-old", "circling", 50),
        arow("a-new", "emergency", 10),
        arow("e-new", "circling", 200, ended_min=30),
        arow("e-old", "emergency", 300, ended_min=120),
    ]
    # the DB sorts; the API must pass that order through and flag `ended`
    rows = [rows[1], rows[0], rows[2], rows[3]]
    _app, c = make(FakeDb(rows), health=fresh())
    with c:
        body = c.get("/api/anomalies").json()
    ids = [a["id"] for a in body["anomalies"]]
    assert ids == ["a-new", "a-old", "e-new", "e-old"]
    first, last = body["anomalies"][0], body["anomalies"][2]
    assert first["ended"] is False and first["ended_at"] is None
    assert last["ended"] is True and last["ended_at"] == pytest.approx(
        rows[2]["ended_at"].timestamp(), abs=0.1
    )
    assert first["started_at"] == pytest.approx(
        rows[0]["started_at"].timestamp(), abs=0.1
    )
    assert first["details"] == {"k": 1} and first["lon"] == 1.5
    assert body["active"] == {"total": 2, "by_type": {"emergency": 1, "circling": 1}}
    assert set(first) == {
        "id", "type", "entity_kind", "entity_id", "label", "started_at", "updated_at",
        "ended_at", "lon", "lat", "details", "ended",
    }  # fmt: skip
    assert body["ports"]["total"] == len(load_major_ports())


def test_anomalies_query_orders_active_first_then_newest():
    db = FakeDb()
    _app, c = make(db, health=fresh())
    with c:
        c.get("/api/anomalies")
    sql = next(s for s in db.calls if "FROM anomalies" in s and "GROUP BY" not in s)
    flat = " ".join(sql.split())
    assert "ended_at IS NULL OR ended_at >" in flat
    assert "ORDER BY (ended_at IS NULL) DESC, started_at DESC" in flat
    assert "LIMIT" in flat


ALL_FALSE = {t: False for t in TYPES}


def test_anomalies_stale_per_type():
    old = health_mapping(
        {"emergency": 5, "circling": 7 * 60, "dark_ship": 5, "port_congestion": 5}
    )
    _app, c = make(FakeDb(), health=old)  # circling: 7 min > 3 x 120 s
    with c:
        body = c.get("/api/anomalies").json()
    assert body["stale_types"] == {**ALL_FALSE, "circling": True}
    assert "stale" not in body and "checked_at" not in body  # per type only
    ck = body["checked_at_types"]
    assert ck["circling"] == pytest.approx(time.time() - 7 * 60, abs=5)
    assert ck["emergency"] == pytest.approx(time.time() - 5, abs=5)

    _app, c = make(FakeDb(), health=fresh())
    with c:
        assert c.get("/api/anomalies").json()["stale_types"] == ALL_FALSE

    missing = health_mapping(
        {"emergency": 5, "circling": 5, "dark_ship": 5, "port_congestion": None}
    )
    _app, c = make(FakeDb(), health=missing)
    with c:
        body = c.get("/api/anomalies").json()
    assert body["stale_types"] == {**ALL_FALSE, "port_congestion": True}
    assert body["checked_at_types"]["port_congestion"] is None

    _app, c = make(FakeDb(), health={})  # analytics never ran
    with c:
        body = c.get("/api/anomalies").json()
    assert body["stale_types"] == {t: True for t in TYPES}
    assert body["checked_at_types"] == {t: None for t in TYPES}


def test_ports_stale_follows_port_congestion_only():
    h = health_mapping(
        {"emergency": 5, "circling": 5, "dark_ship": 3600, "port_congestion": 5}
    )
    _app, c = make(FakeDb(), health=h)
    with c:
        assert c.get("/api/ports").json()["stale"] is False
        assert c.get("/api/ports/NLRTM").json()["stale"] is False
    h = health_mapping(
        {"emergency": 5, "circling": 5, "dark_ship": 5, "port_congestion": 3 * 3600}
    )
    _app, c = make(FakeDb(), health=h)
    with c:
        assert c.get("/api/ports").json()["stale"] is True
        assert c.get("/api/ports/NLRTM").json()["stale"] is True
    _app, c = make(FakeDb(), redis=DownRedis())
    with c:
        assert c.get("/api/ports/NLRTM").json()["stale"] is None


def test_anomalies_stale_ignores_leftover_error_after_later_success():
    # last_error is never cleared; only last_ok_at decides.
    h = fresh()
    h["circling.last_error"] = "boom"
    h["circling.last_error_at"] = (NOW - timedelta(hours=1)).isoformat()
    _app, c = make(FakeDb(), health=h)
    with c:
        assert c.get("/api/anomalies").json()["stale_types"] == ALL_FALSE


def test_anomalies_stale_unknown_when_redis_down():
    rows = [arow("a", "circling", 5)]
    _app, c = make(FakeDb(rows), redis=DownRedis())
    with c:
        res = c.get("/api/anomalies")
    body = res.json()
    assert res.status_code == 200
    assert body["stale_types"] == {t: None for t in TYPES}
    assert body["checked_at_types"] == {t: None for t in TYPES}
    assert [a["id"] for a in body["anomalies"]] == ["a"]


async def test_dark_ship_feed_down_leaves_aircraft_detectors_live():
    """The real loop: dark_ship fails with VesselFeedDown, emergency and circling
    succeed; the health the API builds from Redis is stale for dark_ship only."""
    import analytics.main as am
    from analytics.detector import Detector, VesselFeedDown
    from api.anomalies import _build_health

    redis = fakeredis.aioredis.FakeRedis()

    class Conn:
        @contextlib.asynccontextmanager
        async def transaction(self):
            yield

        async def execute(self, sql: str, *args: Any) -> None:
            pass

    class FakePool:
        @contextlib.asynccontextmanager
        async def acquire(self):
            yield Conn()

    async def ok(conn, now):
        return []

    async def feed_down(conn, now):
        raise VesselFeedDown("recent_vessels has 12 rows < 5000")

    async def run(det):
        stop = asyncio.Event()

        async def sleep(s):
            stop.set()

        await am.run_detector(
            det, FakePool(), redis, asyncio.Lock(), stop,
            sleep=sleep, utcnow=lambda: datetime.now(UTC),
        )  # fmt: skip

    orig = am.reconcile

    async def no_reconcile(*a, **k):
        return None

    am.reconcile = no_reconcile
    try:
        await run(Detector("emergency", 60.0, ok))
        await run(Detector("circling", 120.0, ok))
        await run(Detector("dark_ship", 300.0, feed_down))
        await run(Detector("port_congestion", 900.0, ok))
    finally:
        am.reconcile = orig
    h = await _build_health(redis)
    assert h["stale_types"] == {
        "emergency": False,
        "circling": False,
        "dark_ship": True,
        "port_congestion": False,
    }


def test_anomalies_db_down_503():
    _app, c = make(FakeDb(down=True), health=fresh())
    with c:
        res = c.get("/api/anomalies")
        assert res.status_code == 503 and res.json() == {
            "error": "database unavailable"
        }
        assert c.get("/api/ports").status_code == 503
        assert c.get("/api/ports/NLRTM").status_code == 503


def test_anomalies_db_failure_is_cached_not_retried_per_request():
    db = FakeDb(down=True)
    _app, c = make(db, health=fresh())
    with c:
        c.get("/api/anomalies")
        n = len(db.calls)
        for _ in range(3):
            assert c.get("/api/anomalies").status_code == 503
    assert len(db.calls) == n


def test_anomalies_cached():
    db = FakeDb([arow("a", "circling", 5)])
    app, c = make(db, health=fresh())
    with c:
        assert c.get("/api/anomalies").status_code == 200
        n = len(db.calls)
        assert n > 0
        assert c.get("/api/anomalies").status_code == 200
        assert len(db.calls) == n
        app.state.anomaly_cache.expire()
        c.get("/api/anomalies")
        assert len(db.calls) > n


def test_ports_cached_longer_than_anomalies():
    db = FakeDb()
    app, c = make(db, health=fresh())
    with c:
        c.get("/api/ports")
        n = len(db.calls)
        c.get("/api/ports")
        assert len(db.calls) == n
    assert app.state.anomaly_cache.ttls["ports"] == 60.0
    assert app.state.anomaly_cache.ttls["anomalies"] == 10.0


def test_ports_without_counts_are_learning_and_unknown_code_404():
    _app, c = make(FakeDb(), health=fresh())
    with c:
        body = c.get("/api/ports").json()
        assert len(body["ports"]) == len(load_major_ports())
        p = next(p for p in body["ports"] if p["code"] == "NLRTM")
        assert p["n"] is None and p["at"] is None and p["baseline"] is None
        assert p["status"] == "learning" and p["ready_at"] is None
        assert body["stale"] is False  # port_congestion is fresh
        before = len(c.app.state.db.calls)
        assert c.get("/api/ports/XXXXX").status_code == 404
        assert len(c.app.state.db.calls) == before  # unknown code: no DB work


def test_stats_now_has_anomaly_counts():
    rows = [
        arow("a", "circling", 5),
        arow("b", "circling", 6),
        arow("c", "emergency", 7),
        arow("d", "emergency", 9, 3),
    ]
    _app, c = make(FakeDb(rows))
    with c:
        body = c.get("/api/stats/now").json()
    assert body["anomalies"] == {
        "active": 3,
        "by_type": {"circling": 2, "emergency": 1},
    }
    assert "aircraft" in body and "regions" in body  # existing keys unchanged


def test_stats_now_anomalies_null_when_db_down():
    _app, c = make(FakeDb(down=True))
    with c:
        res = c.get("/api/stats/now")
    assert res.status_code == 200
    body = res.json()
    assert body["anomalies"] is None and "aircraft" in body


def test_stats_now_does_not_wait_long_for_anomalies(caplog):
    from api.routes import STATS_ANOMALIES_TIMEOUT_S

    assert STATS_ANOMALIES_TIMEOUT_S == 0.5
    db = FakeDb([arow("a", "circling", 5)])
    db.delay_s = 2.0
    _app, c = make(db)
    with c, caplog.at_level("DEBUG", logger="api.routes"):
        t0 = time.monotonic()
        res = c.get("/api/stats/now")
        took = time.monotonic() - t0
    assert res.status_code == 200
    body = res.json()
    assert body["anomalies"] is None and "aircraft" in body
    assert took < 1.5
    assert any("anomaly counts" in r.getMessage() for r in caplog.records)


def test_stats_now_anomalies_cached():
    db = FakeDb([arow("a", "circling", 5)])
    _app, c = make(db)
    with c:
        c.get("/api/stats/now")
        n = len(db.calls)
        c.get("/api/stats/now")
        assert len(db.calls) == n


def test_ports_failure_leaves_anomalies_200_with_null_ports():
    db = FakeDb([arow("a", "circling", 5)])
    db.ports_down = True
    _app, c = make(db, health=fresh())
    with c:
        res = c.get("/api/anomalies")
        assert res.status_code == 200
        body = res.json()
        assert body["ports"] is None
        assert [a["id"] for a in body["anomalies"]] == ["a"]
        assert body["active"]["total"] == 1
        assert c.get("/api/ports").status_code == 503


def test_failed_build_is_retried_after_the_short_failure_ttl():
    db = FakeDb()
    db.ports_down = True
    app, c = make(db, health=fresh())
    with c:
        assert c.get("/api/ports").status_code == 503
        db.ports_down = False
        assert c.get("/api/ports").status_code == 503  # still remembered
        # age the failure past 10 s, well inside the 60 s ports TTL
        key = "ports"
        t, v, exc = app.state.anomaly_cache._entries[key]
        app.state.anomaly_cache._entries[key] = (t - 11, v, exc)
        assert c.get("/api/ports").status_code == 200


def test_detector_names_match_analytics():
    from analytics.main import DETECTORS as ANALYTICS
    from api.anomalies import DETECTORS as API

    assert set(API) == {d.type for d in ANALYTICS}
