"""FastAPI app: live state fed from Redis Streams, pushed to browsers over /ws."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI

from api.anomalies import AnomalyCache
from api.anomalies import router as anomalies_router
from api.db import Db
from api.live_state import LiveState
from api.replay import reset_slots as reset_replay_slots
from api.replay import router as replay_router
from api.routes import router as api_router
from api.seed import seed_live_state
from api.stats import RightNow
from api.status import StatusCache
from api.tail import TailHealth, note_stream_ids
from api.tail import tail as run_tail
from api.ws import MAX_CLIENTS, PING_INTERVAL_S, RESYNC_INTERVAL_S, Hub
from api.ws import router as ws_router
from shared.redis_client import connect

log = logging.getLogger("api")

DEFAULT_DATABASE_URL = "postgresql://living:living@localhost:5432/living"
DEFAULT_REDIS_URL = "redis://localhost:6379/0"
DELTA_INTERVAL_S = 2.0


def create_app(
    *,
    tail: bool = True,
    seed: bool = True,
    delta_interval: float = DELTA_INTERVAL_S,
    ping_interval: float = PING_INTERVAL_S,
    resync_interval: float = RESYNC_INTERVAL_S,
    max_clients: int = MAX_CLIENTS,
    redis_url: str | None = None,
    database_url: str | None = None,
) -> FastAPI:
    redis_url = redis_url or os.environ.get("REDIS_URL", DEFAULT_REDIS_URL)
    database_url = database_url or os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)

    live = LiveState()
    hub = Hub(
        live,
        ping_interval=ping_interval,
        resync_interval=resync_interval,
        max_clients=max_clients,
    )
    health = TailHealth()
    db = Db(database_url)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        tasks: list[asyncio.Task[None]] = []
        reset_replay_slots(app)  # bound to this loop, fresh on every startup
        redis = app.state.redis
        ids = None
        if tail:
            try:  # tail starts from here; the seed below may overlap, apply() dedupes
                ids = await note_stream_ids(redis)
            except Exception:
                log.exception("could not read stream ids yet, tail will retry")
        if seed:
            await seed_live_state(database_url, live)
        tasks.append(asyncio.create_task(hub.run(delta_interval)))
        if tail:
            app.state.tail_task = asyncio.create_task(
                run_tail(redis, live, health, ids)
            )
            tasks.append(app.state.tail_task)
        try:
            yield
        finally:
            hub.close_all()
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await redis.aclose()
            await db.close()

    app = FastAPI(title="Living Earth API", lifespan=lifespan)
    app.state.live = live
    app.state.hub = hub
    app.state.health = health
    app.state.tail_task = None
    app.state.redis = connect(redis_url)  # lazy: connects on first use
    app.state.db = db
    app.state.right_now = RightNow(live)
    app.state.status_cache = StatusCache()
    app.state.anomaly_cache = AnomalyCache()
    app.state.started_at = time.monotonic()
    app.include_router(ws_router)
    app.include_router(api_router)
    app.include_router(anomalies_router)
    app.include_router(replay_router)

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        task = app.state.tail_task
        return {
            "tail_ok": health.ok and task is not None and not task.done(),
            "tail_restarts": health.restarts,
            "tail_last_error": health.last_error,
            "events_applied": health.applied,
            "events_skipped": health.skipped,
            "clients": len(hub.clients),
            "counts": live.counts(),
        }

    return app


app = create_app()
