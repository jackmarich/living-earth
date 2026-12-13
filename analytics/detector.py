"""Types shared by every detector."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

AnomalyType = Literal["emergency", "circling", "dark_ship", "port_congestion"]


@dataclass(frozen=True)
class Hit:
    subject: str  # ICAO hex / MMSI / UN/LOCODE; never contains ':'
    entity_kind: Literal["aircraft", "vessel", "port"]
    entity_id: str | None  # None for ports
    label: str
    started_at: datetime  # used only when a new episode opens
    lon: float
    lat: float
    details: dict[str, Any]


@dataclass(frozen=True)
class Detector:
    type: AnomalyType
    interval_s: float
    detect: Callable[[Any, datetime], Awaitable[list[Hit]]]  # (asyncpg conn, now)
