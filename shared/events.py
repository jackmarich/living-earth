"""The one event format every collector emits and every consumer reads."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

Kind = Literal["aircraft", "vessel", "earthquake", "fire", "storm"]
Source = Literal[
    "opensky",
    "adsbfi",
    "aisstream",
    "openwaters",
    "usgs",
    "firms",
    "gdacs",
    "nhc",
    "receiver",
]


def utcnow() -> datetime:
    return datetime.now(UTC)


def _text(v: bytes | str) -> str:
    return v.decode() if isinstance(v, bytes) else v


def _opt_float(s: str) -> float | None:
    return float(s) if s != "" else None


def _opt_str(v: float | None) -> str:
    return "" if v is None else repr(float(v))


@dataclass(frozen=True)
class Event:
    source: Source
    kind: Kind
    entity_id: str
    observed_at: datetime
    received_at: datetime
    lon: float
    lat: float
    alt_m: float | None = None
    speed_ms: float | None = None
    heading_deg: float | None = None
    attrs: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("observed_at", "received_at"):
            dt = getattr(self, name)
            if dt.tzinfo is None or dt.utcoffset() is None:
                raise ValueError(f"{name} must be timezone-aware")

    def to_fields(self) -> dict[str, str]:
        return {
            "source": self.source,
            "kind": self.kind,
            "entity_id": self.entity_id,
            "observed_at": self.observed_at.astimezone(UTC).isoformat(),
            "received_at": self.received_at.astimezone(UTC).isoformat(),
            "lon": repr(float(self.lon)),
            "lat": repr(float(self.lat)),
            "alt_m": _opt_str(self.alt_m),
            "speed_ms": _opt_str(self.speed_ms),
            "heading_deg": _opt_str(self.heading_deg),
            "attrs": json.dumps(self.attrs, separators=(",", ":"), ensure_ascii=False),
        }

    @classmethod
    def from_fields(cls, fields: dict[bytes | str, bytes | str]) -> Event:
        f = {_text(k): _text(v) for k, v in fields.items()}
        return cls(
            source=f["source"],  # type: ignore[arg-type]
            kind=f["kind"],  # type: ignore[arg-type]
            entity_id=f["entity_id"],
            observed_at=datetime.fromisoformat(f["observed_at"]),
            received_at=datetime.fromisoformat(f["received_at"]),
            lon=float(f["lon"]),
            lat=float(f["lat"]),
            alt_m=_opt_float(f["alt_m"]),
            speed_ms=_opt_float(f["speed_ms"]),
            heading_deg=_opt_float(f["heading_deg"]),
            attrs=json.loads(f["attrs"]) if f.get("attrs") else {},
        )
