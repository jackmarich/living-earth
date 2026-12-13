"""Run collectors by name: `python -m collectors usgs`."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from collections.abc import Awaitable, Callable

import httpx
import redis.asyncio as aioredis

from collectors.runtime import run_polling
from collectors.usgs import USGS_INTERVAL_S, fetch_usgs
from shared.events import Event, Source

DEFAULT_REDIS_URL = "redis://localhost:6379/0"


def _usgs(client: httpx.AsyncClient) -> tuple[Source, Callable[[], Awaitable[list[Event]]], Callable[[], float]]:
    return "usgs", lambda: fetch_usgs(client), lambda: float(USGS_INTERVAL_S)


# name -> factory(client) returning (source, fetch, interval). Extend here to add collectors.
REGISTRY: dict[str, Callable[[httpx.AsyncClient], tuple[Source, Callable[[], Awaitable[list[Event]]], Callable[[], float]]]] = {
    "usgs": _usgs,
}


async def run(names: list[str]) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    redis = aioredis.from_url(os.environ.get("REDIS_URL", DEFAULT_REDIS_URL))
    try:
        async with httpx.AsyncClient() as client:
            tasks = []
            for name in names:
                source, fetch, interval = REGISTRY[name](client)
                tasks.append(run_polling(source=source, fetch=fetch, interval=interval, redis=redis, stop=stop))
            await asyncio.gather(*tasks)
    finally:
        await redis.aclose()


def main(argv: list[str] | None = None) -> int:
    names = sys.argv[1:] if argv is None else argv
    unknown = [n for n in names if n not in REGISTRY]
    if not names or unknown:
        what = f"unknown collector(s): {', '.join(unknown)}" if unknown else "no collector named"
        print(f"{what}; available: {', '.join(sorted(REGISTRY))}", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(run(names))
    return 0


if __name__ == "__main__":
    sys.exit(main())
