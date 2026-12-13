"""The writer stays healthy while a slow migration runs (first v2 deploy)."""

import asyncio
import contextlib
import time

import writer.main as wm
from shared.heartbeat import is_fresh


class FakePool:
    @contextlib.asynccontextmanager
    async def acquire(self):
        yield object()


async def test_heartbeat_ticks_while_a_slow_migration_runs(tmp_path, monkeypatch):
    hb = tmp_path / "heartbeat"
    monkeypatch.setenv("HEARTBEAT_FILE", str(hb))
    seen: list[bool] = []

    async def slow_migrate(conn):
        # Like 004's index build: much longer than one beat interval. Remove the
        # file each round; only a beat during the migration can bring it back.
        for _ in range(4):
            hb.unlink(missing_ok=True)
            await asyncio.sleep(0.12)
            seen.append(hb.exists())
        return ["004_replay"]

    monkeypatch.setattr(wm, "migrate", slow_migrate)
    applied = await wm.migrate_with_heartbeat(FakePool(), beat_s=0.05)

    assert applied == ["004_replay"]
    assert seen == [True] * 4  # a fresh beat in every 0.12 s window
    assert is_fresh(hb)
    # The beats stop with the migration: from here only stream progress counts.
    hb.unlink()
    await asyncio.sleep(0.15)
    assert not hb.exists()


async def test_heartbeat_stops_when_the_migration_fails(tmp_path, monkeypatch):
    hb = tmp_path / "heartbeat"
    monkeypatch.setenv("HEARTBEAT_FILE", str(hb))

    async def broken_migrate(conn):
        await asyncio.sleep(0.06)
        raise RuntimeError("bad migration")

    monkeypatch.setattr(wm, "migrate", broken_migrate)
    t0 = time.monotonic()
    try:
        await wm.migrate_with_heartbeat(FakePool(), beat_s=0.02)
    except RuntimeError as exc:
        assert str(exc) == "bad migration"
    else:
        raise AssertionError("the migration error must propagate")
    assert time.monotonic() - t0 < 1
    hb.unlink()
    await asyncio.sleep(0.1)
    assert not hb.exists()


def test_beat_interval_fits_the_healthcheck():
    from shared.heartbeat import DEFAULT_MAX_AGE_S

    assert wm.MIGRATE_BEAT_S * 3 <= DEFAULT_MAX_AGE_S
