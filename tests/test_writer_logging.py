"""Poison entries cost one log line each, not a traceback (tracebacks at DEBUG)."""

from __future__ import annotations

import contextlib
import logging

import fakeredis.aioredis

from writer.main import Writer


class NoDbPool:
    """A pool that is never needed: every entry in the batch is poison."""

    @contextlib.asynccontextmanager
    async def acquire(self):
        class Conn:
            def transaction(self):
                return contextlib.nullcontext()

        yield Conn()


async def test_poison_entry_logs_one_line_without_traceback(caplog):
    redis = fakeredis.aioredis.FakeRedis()
    resp = [
        (b"events:aircraft", [(b"1-0", {b"kind": b"aircraft"}), (b"2-0", {b"x": b"y"})])
    ]
    caplog.set_level(logging.INFO, logger="writer")
    w = Writer(redis, NoDbPool())
    await w.ensure_groups()
    assert await w._handle(resp) == 2
    recs = [r for r in caplog.records if r.name == "writer"]
    assert len(recs) == 2
    assert all(r.levelno == logging.WARNING and r.exc_info is None for r in recs)
    assert "1-0" in recs[0].getMessage() and "KeyError" in recs[0].getMessage()


async def test_poison_traceback_available_at_debug(caplog):
    redis = fakeredis.aioredis.FakeRedis()
    caplog.set_level(logging.DEBUG, logger="writer")
    w = Writer(redis, NoDbPool())
    await w.ensure_groups()
    await w._handle([(b"events:aircraft", [(b"1-0", {b"kind": b"aircraft"})])])
    assert any(r.levelno == logging.DEBUG and r.exc_info for r in caplog.records)
