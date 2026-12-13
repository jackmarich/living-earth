"""WebSocket hub: snapshot on connect, then batched deltas; slow clients are dropped.

Abuse limits: the serialized snapshot is cached per layer set and rebuilt at most
once per tick, `layers`/`resync` requests are served at most once per
RESYNC_INTERVAL_S per client (extra requests coalesce into one), and the number
of connections is capped.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import time
from typing import Any

from fastapi import APIRouter, WebSocket

from api.live_state import FIELDS, LiveState

log = logging.getLogger("api.ws")

SEND_TIMEOUT_S = 5.0  # deltas and pings
# The default (all layers) snapshot, measured 2026-12-13 on the dev stack: 35k
# vessels 2.8 MB raw / ~830 KB deflated, 18.6k fire cells 1.1 MB / ~260 KB,
# plus ~280 KB deflated for 12k aircraft (v1): ~5 MB raw, ~1.4 MB on the wire
# with permessage-deflate. 30 s covers a link down to ~0.4 Mbit/s.
SNAPSHOT_SEND_TIMEOUT_S = 30.0
QUEUE_SIZE = 16
PING_INTERVAL_S = 15.0
HELLO_TIMEOUT_S = 1.0
RESYNC_INTERVAL_S = 2.0
MAX_CLIENTS = 300

router = APIRouter()


def _dumps(msg: dict[str, Any]) -> str:
    return json.dumps(msg, separators=(",", ":"), allow_nan=False)


class Client:
    def __init__(self, ws: Any, kinds: set[str], queue_size: int) -> None:
        self.ws = ws
        self.kinds = kinds
        # (text, send timeout in seconds)
        self.queue: asyncio.Queue[tuple[str, float]] = asyncio.Queue(maxsize=queue_size)
        self.last_enqueued = time.monotonic()
        self.last_snapshot = -math.inf
        self.pending_resync = False
        self.pending_kinds: set[str] | None = None
        self.sender: asyncio.Task[None] | None = None


class Hub:
    def __init__(
        self,
        live: LiveState,
        send_timeout: float = SEND_TIMEOUT_S,
        queue_size: int = QUEUE_SIZE,
        ping_interval: float = PING_INTERVAL_S,
        snapshot_timeout: float = SNAPSHOT_SEND_TIMEOUT_S,
        resync_interval: float = RESYNC_INTERVAL_S,
        max_clients: int = MAX_CLIENTS,
    ) -> None:
        self.live = live
        self.send_timeout = send_timeout
        self.snapshot_timeout = snapshot_timeout
        self.resync_interval = resync_interval
        self.max_clients = max_clients
        self.queue_size = queue_size
        self.ping_interval = ping_interval
        self.clients: set[Client] = set()
        self.connections = 0  # open sockets, including ones still in the hello phase
        self._closers: set[asyncio.Task[None]] = set()
        # Serialized snapshots by layer set. Cleared on every tick that drained
        # changes, so a cached snapshot plus the next delta is always complete.
        self._snapshots: dict[frozenset[str], str] = {}

    def snapshot_text(self, kinds: frozenset[str]) -> str:
        text = self._snapshots.get(kinds)
        if text is None:
            text = self._snapshots[kinds] = _dumps(self.live.snapshot(set(kinds)))
        return text

    # -- client lifecycle -------------------------------------------------
    def register(self, ws: Any, kinds: set[str]) -> Client:
        c = Client(ws, kinds, self.queue_size)
        self.clients.add(c)
        self._send_snapshot(c, time.monotonic())
        c.sender = asyncio.create_task(self._send_loop(c))
        return c

    def resync(self, c: Client, kinds: set[str] | None = None) -> None:
        """Replace anything queued with a fresh snapshot, at most once per
        `resync_interval`; requests inside the window coalesce into one, served
        on a later tick with the latest kinds."""
        if kinds is not None:
            c.pending_kinds = kinds
        now = time.monotonic()
        if now - c.last_snapshot >= self.resync_interval:
            self._send_snapshot(c, now)
        else:
            c.pending_resync = True

    def _send_snapshot(self, c: Client, now: float) -> None:
        if c.pending_kinds is not None:
            c.kinds, c.pending_kinds = c.pending_kinds, None
        c.pending_resync = False
        c.last_snapshot = now
        while not c.queue.empty():
            c.queue.get_nowait()
        self._enqueue(c, self.snapshot_text(frozenset(c.kinds)), self.snapshot_timeout)

    def unregister(self, c: Client) -> None:
        self.clients.discard(c)
        if c.sender and c.sender is not asyncio.current_task():
            c.sender.cancel()

    def close_all(self) -> None:
        for c in list(self.clients):
            self.unregister(c)
        for t in self._closers:
            t.cancel()

    def _drop(self, c: Client, why: str) -> None:
        if c not in self.clients:
            return
        log.warning("dropping websocket client: %s", why)
        self.unregister(c)
        task = asyncio.create_task(self._close(c))
        self._closers.add(task)
        task.add_done_callback(self._closers.discard)

    @staticmethod
    async def _close(c: Client) -> None:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(c.ws.close(code=1013), timeout=2.0)

    # -- sending ----------------------------------------------------------
    def _enqueue(self, c: Client, text: str, timeout: float | None = None) -> None:
        try:
            c.queue.put_nowait(
                (text, self.send_timeout if timeout is None else timeout)
            )
            c.last_enqueued = time.monotonic()
        except asyncio.QueueFull:
            self._drop(c, "send queue full")

    async def _send_loop(self, c: Client) -> None:
        try:
            while True:
                text, timeout = await c.queue.get()
                await asyncio.wait_for(c.ws.send_text(text), timeout=timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.debug("send failed", exc_info=True)
            self._drop(c, f"send failed: {exc!r}")

    def broadcast(self) -> None:
        """Drain pending changes once and fan them out, filtered per client."""
        delta = self.live.drain_changes()
        if delta["layers"]:
            self._snapshots.clear()
        by_kinds: dict[frozenset[str], str | None] = {}
        now = time.monotonic()
        for c in list(self.clients):
            text = None
            if delta["layers"]:
                key = frozenset(c.kinds)
                if key not in by_kinds:
                    layers = {k: v for k, v in delta["layers"].items() if k in key}
                    by_kinds[key] = (
                        _dumps({**delta, "layers": layers}) if layers else None
                    )
                text = by_kinds[key]
            if text is not None:
                self._enqueue(c, text)
            elif now - c.last_enqueued >= self.ping_interval:
                self._enqueue(
                    c, _dumps({"t": "ping", "server_time": round(time.time(), 3)})
                )
        for c in list(self.clients):
            if c.pending_resync and now - c.last_snapshot >= self.resync_interval:
                self._send_snapshot(c, now)

    async def run(self, interval: float, expire_every: float = 10.0) -> None:
        from datetime import UTC, datetime

        last_expire = 0.0
        while True:
            await asyncio.sleep(interval)
            try:
                if time.monotonic() - last_expire >= expire_every:
                    self.live.expire(datetime.now(UTC))
                    last_expire = time.monotonic()
                self.broadcast()
            except Exception:
                log.exception("broadcast tick failed")


def _parse_kinds(msg: Any) -> set[str] | None:
    """Kinds from a `layers` message, or None if it is malformed."""
    kinds = msg.get("kinds")
    if not isinstance(kinds, list):
        return None
    return {k for k in kinds if isinstance(k, str) and k in FIELDS}


def _decode(message: dict[str, Any]) -> Any:
    raw = message.get("text")
    if raw is None and message.get("bytes") is not None:
        raw = message["bytes"].decode("utf-8", "replace")
    try:
        msg = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return msg if isinstance(msg, dict) else None


@router.websocket("/ws")
async def ws_endpoint(websocket: WebSocket) -> None:
    hub: Hub = websocket.app.state.hub
    await websocket.accept()
    if hub.connections >= hub.max_clients:
        log.warning("refusing websocket: %d connections open", hub.connections)
        with contextlib.suppress(Exception):
            await websocket.close(code=1013)
        return
    hub.connections += 1
    try:
        await _serve(hub, websocket)
    finally:
        hub.connections -= 1


async def _serve(hub: Hub, websocket: WebSocket) -> None:
    kinds = set(FIELDS)
    try:
        first = await asyncio.wait_for(websocket.receive(), timeout=HELLO_TIMEOUT_S)
    except TimeoutError:
        first = None
    if first is not None:
        if first["type"] == "websocket.disconnect":
            return
        msg = _decode(first)
        if msg and msg.get("t") == "layers" and (k := _parse_kinds(msg)) is not None:
            kinds = k
    client = hub.register(websocket, kinds)
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            msg = _decode(message)
            if not msg:
                continue
            if msg.get("t") == "layers":
                if (k := _parse_kinds(msg)) is not None:
                    hub.resync(client, k)
            elif msg.get("t") == "resync":
                hub.resync(client)
    except Exception:
        log.debug("websocket receive ended", exc_info=True)
    finally:
        hub.unregister(client)
