"""Major ports watched for congestion, and the rule that calls one "busy".
Used by analytics (the detector) and the API (port status), so both agree."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Literal

MAJOR_PORTS_PATH = Path(__file__).with_name("major_ports.json")

LEARNING_H = 72
BUSY_RATIO = 1.5
BUSY_MIN_EXTRA = 10
BASELINE_DAYS = 7
BASELINE_EXCLUDE_H = 6

PortState = Literal["normal", "busy", "learning"]


@dataclass(frozen=True)
class MajorPort:
    code: str
    name: str
    locode_name: str
    country: str
    lon: float
    lat: float
    radius_km: int


@cache
def _load(path: Path) -> list[MajorPort]:
    return [MajorPort(**p) for p in json.loads(path.read_text(encoding="utf-8"))]


def load_major_ports(path: Path = MAJOR_PORTS_PATH) -> list[MajorPort]:
    return _load(Path(path))


def port_status(
    n: int | None, baseline: float | None, first_at: datetime | None, now: datetime
) -> tuple[PortState, datetime | None]:
    """(state, ready_at). Learning until 72 h of counts exist and a baseline can
    be computed; busy when n is at least 1.5x the baseline and at least 10 above it."""
    if first_at is None:
        return "learning", None
    ready_at = first_at + timedelta(hours=LEARNING_H)
    if now < ready_at:
        return "learning", ready_at
    if baseline is None:
        return "learning", None
    if n is not None and n >= max(BUSY_RATIO * baseline, baseline + BUSY_MIN_EXTRA):
        return "busy", None
    return "normal", None


# $1 = now. Per port: first count ever, the median of counts from the last 7 days
# excluding the latest 6 hours (so a building jam does not raise its own baseline),
# and the latest (n, at).
PORT_BASELINE_SQL = f"""
SELECT port,
       min(at) AS first_at,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY n)
         FILTER (WHERE at >= $1::timestamptz - interval '{BASELINE_DAYS} days'
                   AND at < $1::timestamptz - interval '{BASELINE_EXCLUDE_H} hours') AS baseline,
       (array_agg(n ORDER BY at DESC))[1] AS latest_n,
       max(at) AS latest_at
FROM port_counts
WHERE at <= $1::timestamptz
GROUP BY port
"""
