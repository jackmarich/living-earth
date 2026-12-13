from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

import pytest
from starlette.testclient import TestClient

from api.main import create_app
from api.ws import Hub
from shared.events import Event

T = datetime.now(UTC)


def plane(eid="abc123", lon=10.0) -> Event:
    return Event(
        source="adsbfi", kind="aircraft", entity_id=eid, observed_at=T, received_at=T,
        lon=lon, lat=50.0, alt_m=1.0, speed_ms=2.0, heading_deg=3.0, attrs={"callsign": "X"},
    )  # fmt: skip


def quake(eid="us1") -> Event:
    return Event(
        source="usgs", kind="earthquake", entity_id=eid, observed_at=T, received_at=T,
        lon=1.0, lat=2.0, attrs={"mag": 5.0, "place": "P", "depth_km": 3.0},
    )  # fmt: skip


@pytest.fixture
def app():
    return create_app(tail=False, seed=False, delta_interval=0.05)


def test_ws_snapshot_then_delta(app):
    with TestClient(app) as c, c.websocket_connect("/ws") as ws:
        ws.send_json({"t": "layers", "kinds": ["aircraft"]})
        snap = ws.receive_json()
        assert snap["t"] == "snapshot" and list(snap["layers"]) == ["aircraft"]
        assert snap["layers"]["aircraft"]["rows"] == []
        app.state.live.apply(plane())
        app.state.live.apply(quake())  # filtered out for this client
        delta = ws.receive_json()
        assert delta["t"] == "delta"
        assert list(delta["layers"]) == ["aircraft"]
        assert delta["layers"]["aircraft"]["upsert"][0][0] == "abc123"


def test_ws_default_is_all_kinds_after_timeout(app):
    app.state.live.apply(plane())
    app.state.live.apply(quake())
    with TestClient(app) as c, c.websocket_connect("/ws") as ws:
        snap = ws.receive_json()  # client sends nothing: default after ~1 s
        assert set(snap["layers"]) == {"aircraft", "earthquake"}
        assert len(snap["layers"]["aircraft"]["rows"]) == 1


def test_ws_resync_sends_snapshot(app):
    with TestClient(app) as c, c.websocket_connect("/ws") as ws:
        ws.send_json({"t": "layers", "kinds": ["aircraft"]})
        assert ws.receive_json()["t"] == "snapshot"
        app.state.live.apply(plane())
        assert ws.receive_json()["t"] == "delta"
        ws.send_json({"t": "resync"})
        snap = ws.receive_json()
        assert snap["t"] == "snapshot"
        assert len(snap["layers"]["aircraft"]["rows"]) == 1


def test_ws_layers_change_sends_snapshot_of_new_kinds(app):
    with TestClient(app) as c, c.websocket_connect("/ws") as ws:
        ws.send_json({"t": "layers", "kinds": ["aircraft"]})
        ws.receive_json()
        ws.send_json({"t": "layers", "kinds": ["earthquake"]})
        snap = ws.receive_json()
        assert list(snap["layers"]) == ["earthquake"]


def test_ws_garbage_messages_ignored(app):
    with TestClient(app) as c, c.websocket_connect("/ws") as ws:
        ws.send_json({"t": "layers", "kinds": ["aircraft", "bogus"]})
        assert list(ws.receive_json()["layers"]) == ["aircraft"]
        ws.send_text("not json")
        ws.send_json([1, 2])
        ws.send_json({"t": "layers", "kinds": "aircraft"})
        ws.send_json({"t": "resync"})
        assert ws.receive_json()["t"] == "snapshot"


def test_ws_ping_when_idle():
    app = create_app(tail=False, seed=False, delta_interval=0.02, ping_interval=0.1)
    with TestClient(app) as c, c.websocket_connect("/ws") as ws:
        ws.send_json({"t": "layers", "kinds": ["aircraft"]})
        ws.receive_json()
        msg = ws.receive_json()
        assert msg["t"] == "ping" and isinstance(msg["server_time"], float)


def test_healthz(app):
    with TestClient(app) as c:
        body = c.get("/healthz").json()
        assert body["counts"] == {"aircraft": 0, "earthquake": 0}
        assert "tail_ok" in body


class StuckWS:
    """A client whose socket never accepts a write."""

    closed = False

    async def send_text(self, text):
        await asyncio.sleep(3600)

    async def close(self, code=1000):
        self.closed = True


class FastWS:
    def __init__(self):
        self.sent = []

    async def send_text(self, text):
        self.sent.append(json.loads(text))

    async def close(self, code=1000):
        pass


async def test_slow_client_dropped_without_blocking_others():
    from api.live_state import LiveState

    live = LiveState()
    hub = Hub(live, send_timeout=0.05, queue_size=4)
    stuck, fast = StuckWS(), FastWS()
    hub.register(stuck, {"aircraft"})
    hub.register(fast, {"aircraft"})
    for i in range(10):
        live.apply(plane(f"p{i}"))
        hub.broadcast()
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.2)
    assert len(hub.clients) == 1
    assert stuck.closed
    deltas = [m for m in fast.sent if m["t"] == "delta"]
    assert sum(len(m["layers"]["aircraft"]["upsert"]) for m in deltas) == 10
    hub.close_all()
