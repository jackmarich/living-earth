import asyncio
import time

from shared.heartbeat import beat, heartbeat_loop, is_fresh


def test_beat_creates_and_refreshes(tmp_path):
    p = tmp_path / "hb"
    assert not is_fresh(p)  # missing file is unhealthy
    beat(p)
    assert is_fresh(p)


def test_stale_file_is_unhealthy(tmp_path):
    p = tmp_path / "hb"
    beat(p)
    assert not is_fresh(p, max_age_s=60, now=time.time() + 120)


def test_beat_noop_without_env(monkeypatch):
    monkeypatch.delenv("HEARTBEAT_FILE", raising=False)
    beat()  # must not raise


async def test_heartbeat_loop_beats_and_stops(tmp_path):
    p = tmp_path / "hb"
    stop = asyncio.Event()
    task = asyncio.create_task(heartbeat_loop(stop, interval_s=0.01, path=p))
    await asyncio.sleep(0.05)
    assert is_fresh(p)
    stop.set()
    await asyncio.wait_for(task, 1)
