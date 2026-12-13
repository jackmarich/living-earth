"""Lazy asyncpg pool: the API starts and serves live data even when Postgres is down."""

from __future__ import annotations

import asyncio
from typing import Any

import asyncpg

QUERY_TIMEOUT_S = 3.0


class Db:
    def __init__(self, url: str) -> None:
        self.url = url
        self._pool: asyncpg.Pool | None = None
        self._lock = asyncio.Lock()

    async def _get(self) -> asyncpg.Pool:
        async with self._lock:
            if self._pool is None:  # min_size=0: no connection is made here
                self._pool = await asyncpg.create_pool(
                    self.url, min_size=0, max_size=4, timeout=QUERY_TIMEOUT_S
                )
            return self._pool

    async def fetch(
        self, sql: str, *args: Any, timeout: float = QUERY_TIMEOUT_S
    ) -> list[Any]:
        """Acquire plus query, bounded by `timeout` seconds overall."""

        async def run() -> list[Any]:
            pool = await self._get()
            return await pool.fetch(sql, *args, timeout=timeout)

        return await asyncio.wait_for(run(), timeout)

    async def close(self) -> None:
        if self._pool is not None:
            pool, self._pool = self._pool, None
            await pool.close()
