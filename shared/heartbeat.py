"""Heartbeat file for container healthchecks.

A process proves it is making progress by touching a file; the healthcheck
(`python -m shared.heartbeat`) fails if the file is missing or stale.
Disabled (no-op) unless HEARTBEAT_FILE is set.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

DEFAULT_MAX_AGE_S = 60.0


def heartbeat_path() -> Path | None:
    p = os.environ.get("HEARTBEAT_FILE")
    return Path(p) if p else None


def beat(path: Path | None = None) -> None:
    path = path or heartbeat_path()
    if path is not None:
        path.touch()


def is_fresh(path: Path, max_age_s: float = DEFAULT_MAX_AGE_S, now: float | None = None) -> bool:
    try:
        age = (time.time() if now is None else now) - path.stat().st_mtime
    except OSError:
        return False
    return age <= max_age_s


async def heartbeat_loop(stop: asyncio.Event, interval_s: float = 10.0, path: Path | None = None) -> None:
    """Beat while the event loop is alive (catches a dead/blocked process)."""
    while not stop.is_set():
        beat(path)
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval_s)
        except TimeoutError:
            pass


if __name__ == "__main__":
    p = heartbeat_path()
    sys.exit(0 if p is not None and is_fresh(p) else 1)
