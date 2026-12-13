"""The one way services open Redis: with timeouts, so a dead connection fails
fast instead of hanging a request or a consumer loop forever."""

from __future__ import annotations

import redis.asyncio as aioredis

# Must stay above every blocking XREAD/XREADGROUP `block` (1 s today), or a
# healthy idle block would be cut off as a timeout.
SOCKET_TIMEOUT_S = 10.0
CONNECT_TIMEOUT_S = 5.0
HEALTH_CHECK_INTERVAL_S = 30


def connect(url: str) -> aioredis.Redis:
    """Lazy client: connects on first use."""
    return aioredis.from_url(
        url,
        socket_timeout=SOCKET_TIMEOUT_S,
        socket_connect_timeout=CONNECT_TIMEOUT_S,
        health_check_interval=HEALTH_CHECK_INTERVAL_S,
    )
