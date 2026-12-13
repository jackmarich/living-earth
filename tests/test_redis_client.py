"""Every service's Redis client has timeouts, and blocking reads stay inside them."""

from __future__ import annotations

import os

import pytest

from shared.redis_client import SOCKET_TIMEOUT_S, connect


def test_client_has_socket_timeout_and_health_checks():
    r = connect("redis://localhost:6379/0")
    kw = r.connection_pool.connection_kwargs
    assert kw["socket_timeout"] == SOCKET_TIMEOUT_S == 10.0
    assert kw["socket_connect_timeout"] == 5.0
    assert kw["health_check_interval"] == 30


def test_blocking_reads_block_for_less_than_the_socket_timeout():
    from api import tail
    from writer import main as writer

    assert tail.BLOCK_MS / 1000 < SOCKET_TIMEOUT_S
    assert writer.BLOCK_MS / 1000 < SOCKET_TIMEOUT_S


def test_services_use_the_shared_client():
    import inspect

    import api.main
    import collectors.__main__
    import writer.main

    for mod in (api.main, collectors.__main__, writer.main):
        src = inspect.getsource(mod)
        assert "from_url(" not in src, mod.__name__
        assert "connect(" in src, mod.__name__


@pytest.mark.integration
async def test_blocking_xread_works_through_the_client():
    r = connect(os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"))
    try:
        await r.delete("test:block")
        assert await r.xread({"test:block": "$"}, block=1000) == []
        await r.xadd("test:block", {"a": "1"})
        resp = await r.xread({"test:block": "0"}, block=1000)
        assert resp and resp[0][1][0][1] == {b"a": b"1"}
    finally:
        await r.delete("test:block")
        await r.aclose()
