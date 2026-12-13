"""WebSocket hub: snapshot on connect, then batched deltas; slow clients are dropped."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from typing import Any

from fastapi import APIRouter, WebSocket

from api.live_state import FIELDS, LiveState

log = logging.getLogger("api.ws")

SEND_TIMEOUT_S = 5.0
QUEUE_SIZE = 16
PING_INTERVAL_S = 15.0
HELLO_TIMEOUT_S = 1.0

router = APIRouter()


def _dumps(msg: dict[str, Any]) -> str:
    return json.dumps(msg, separators=(",", ":"), allow_nan=False)


class Client:
    def __init__(self, ws: Any, kinds: set[str], queue_size: int) -> None:
        self.ws = ws
        self.kinds = kinds
        self.queue: asyncio.Queue[str] = asyncio.Queue(maxsize=queue_size)
        self.last_enqueued = time.monotonic()
        self.sender: asyncio.Task[None] | None = None


class Hub:
    def __init__(
        self,
        live: LiveState,
        send_timeout: float = SEND_TIMEOUT_S,
        queue_size: int = QUEUE_SIZE,
        ping_interval: float = PING_INTERVAL_S,
    ) -> None:
        self.live = live
        self.send_timeout = send_timeout
        self.queue_size = queue_size
        self.ping_interval = ping_interval
        self.clients: set[Client] = set()
        self._closers: set[asyncio.Task[None]] = set()

    # -- client lifecycle -------------------------------------------------
    def register(self, ws: Any, kinds: set[str]) -> Client:
        c = Client(ws, kinds, self.queue_size)
        self.clients.add(c)
        self._enqueue(c, _dumps(self.live.snapshot(kinds)))
        c.sender = asyncio.create_task(self._send_loop(c))
        return c

    def resync(self, c: Client, kinds: set[str] | None = None) -> None:
        """Replace anything still queued with a fresh snapshot."""
        if kinds is not None:
            c.kinds = kinds
        while not c.queue.empty():
            c.queue.get_nowait()
        self._enqueue(c, _dumps(self.live.snapshot(c.kinds)))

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
    def _enqueue(self, c: Client, text: str) -> None:
        try:
            c.queue.put_nowait(text)
            c.last_enqueued = time.monotonic()
        except asyncio.QueueFull:
            self._drop(c, "send queue full")

    async def _send_loop(self, c: Client) -> None:
        try:
            while True:
                text = await c.queue.get()
                await asyncio.wait_for(c.ws.send_text(text), timeout=self.send_timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.debug("send failed", exc_info=True)
            self._drop(c, f"send failed: {exc!r}")

    def broadcast(self) -> None:
        """Drain pending changes once and fan them out, filtered per client."""
        delta = self.live.drain_changes()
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
