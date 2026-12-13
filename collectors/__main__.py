"""Run collectors by name: `python -m collectors usgs`."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from collections.abc import Callable
from typing import Any

import httpx

from collectors.adsbfi import REQUEST_SPACING_S, make_fetch
from collectors.firms import make_collector as make_firms
from collectors.gdacs import make_collector as make_gdacs
from collectors.openwaters import make_collector as make_openwaters
from collectors.runtime import Collector, run_polling
from collectors.usgs import USGS_INTERVAL_S, fetch_usgs
from shared.heartbeat import heartbeat_loop
from shared.redis_client import connect

DEFAULT_REDIS_URL = "redis://localhost:6379/0"


def _usgs(client: httpx.AsyncClient, redis: Any) -> Collector:
    return "usgs", lambda: fetch_usgs(client), lambda: float(USGS_INTERVAL_S)


def _adsbfi(client: httpx.AsyncClient, redis: Any) -> Collector:
    return "adsbfi", make_fetch(client, redis), lambda: REQUEST_SPACING_S


# name -> factory(client, redis) returning (source, fetch, interval). Extend here to add collectors.
REGISTRY: dict[str, Callable[[httpx.AsyncClient, Any], Collector]] = {
    "usgs": _usgs,
    "adsbfi": _adsbfi,
    "openwaters": make_openwaters,
    "firms": make_firms,
    "gdacs": make_gdacs,
}


async def run(names: list[str]) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    redis = connect(os.environ.get("REDIS_URL", DEFAULT_REDIS_URL))
    try:
        async with httpx.AsyncClient() as client:
            tasks = []
            for name in names:
                source, fetch, interval = REGISTRY[name](client, redis)
                tasks.append(
                    run_polling(
                        source=source,
                        fetch=fetch,
                        interval=interval,
                        redis=redis,
                        stop=stop,
                    )
                )
            # Heartbeat tracks our own process only; upstream failures are
            # handled inside run_polling and must not make the container unhealthy.
            tasks.append(heartbeat_loop(stop))
            await asyncio.gather(*tasks)
    finally:
        await redis.aclose()


def main(argv: list[str] | None = None) -> int:
    names = list(
        dict.fromkeys(sys.argv[1:] if argv is None else argv)
    )  # repeats would double the request rate
    unknown = [n for n in names if n not in REGISTRY]
    if not names or unknown:
        what = (
            f"unknown collector(s): {', '.join(unknown)}"
            if unknown
            else "no collector named"
        )
        print(f"{what}; available: {', '.join(sorted(REGISTRY))}", file=sys.stderr)
        return 2
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    asyncio.run(run(names))
    return 0


if __name__ == "__main__":
    sys.exit(main())
