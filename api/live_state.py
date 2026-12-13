"""In-memory latest state of every live entity, plus the changes since the last drain."""

from __future__ import annotations

import math
import time
from datetime import UTC, datetime
from typing import Any

from shared.ais import ship_category
from shared.events import Event

FIELDS: dict[str, list[str]] = {
    "aircraft": ["id", "lon", "lat", "alt_m", "speed_ms", "heading_deg", "t", "callsign", "on_ground"],
    "earthquake": ["id", "lon", "lat", "mag", "depth_km", "t", "place"],
    "vessel": ["id", "lon", "lat", "speed_ms", "heading_deg", "t", "name", "cat", "flag"],
}  # fmt: skip

AIRCRAFT_TTL_S = 900.0
EARTHQUAKE_TTL_S = 24 * 3600.0
VESSEL_TTL_S = 1800.0


def _num(v: Any, digits: int) -> float | None:
    """A finite, rounded float, or None. Keeps NaN/Infinity off the wire."""
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        return None
    return round(float(v), digits)


def _text(v: Any) -> str | None:
    return v.strip() or None if isinstance(v, str) else None


def _updated_epoch(e: Event) -> float | None:
    raw = e.attrs.get("updated")
    if not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt.timestamp() if dt.tzinfo else None


def _aircraft_row(e: Event) -> list[Any]:
    return [
        e.entity_id, round(e.lon, 4), round(e.lat, 4), _num(e.alt_m, 1), _num(e.speed_ms, 1),
        _num(e.heading_deg, 1), round(e.observed_at.timestamp(), 1),
        _text(e.attrs.get("callsign")), bool(e.attrs.get("on_ground", False)),
    ]  # fmt: skip


def _earthquake_row(e: Event) -> list[Any]:
    a = e.attrs
    return [
        e.entity_id, round(e.lon, 4), round(e.lat, 4), _num(a.get("mag"), 2),
        _num(a.get("depth_km"), 1), round(e.observed_at.timestamp(), 1), _text(a.get("place")),
    ]  # fmt: skip


def _vessel_row(e: Event) -> list[Any]:
    a = e.attrs
    type_code = a.get("type")
    if isinstance(type_code, bool) or not isinstance(type_code, int):
        type_code = None
    return [
        e.entity_id, round(e.lon, 4), round(e.lat, 4), _num(e.speed_ms, 1),
        _num(e.heading_deg, 1), round(e.observed_at.timestamp(), 1), _text(a.get("name")),
        ship_category(type_code), _text(a.get("flag")),
    ]  # fmt: skip


_ROW = {"aircraft": _aircraft_row, "earthquake": _earthquake_row, "vessel": _vessel_row}


class LiveState:
    def __init__(self) -> None:
        self._rows: dict[str, dict[str, list[Any]]] = {k: {} for k in FIELDS}
        # Version = what "newer" means: observation time, or the revision time for quakes.
        self._version: dict[str, dict[str, float]] = {k: {} for k in FIELDS}
        # Entity time used for expiry (observation time).
        self._seen: dict[str, dict[str, float]] = {k: {} for k in FIELDS}
        self._upsert: dict[str, set[str]] = {k: set() for k in FIELDS}
        self._remove: dict[str, set[str]] = {k: set() for k in FIELDS}

    def apply(self, e: Event) -> None:
        kind = e.kind
        if kind not in FIELDS:
            return
        if not (
            math.isfinite(e.lon) and math.isfinite(e.lat)
            and -180 <= e.lon <= 180 and -90 <= e.lat <= 90
        ):  # fmt: skip
            return
        observed = e.observed_at.timestamp()
        version = observed
        if kind == "earthquake":
            version = max(observed, _updated_epoch(e) or observed)
        held = self._version[kind].get(e.entity_id)
        if held is not None and version < held:
            return
        eid = e.entity_id
        self._rows[kind][eid] = _ROW[kind](e)
        self._version[kind][eid] = version
        self._seen[kind][eid] = observed
        self._upsert[kind].add(eid)
        self._remove[kind].discard(eid)

    def expire(self, now: datetime) -> None:
        t = now.astimezone(UTC).timestamp()
        for kind, ttl in (
            ("aircraft", AIRCRAFT_TTL_S),
            ("earthquake", EARTHQUAKE_TTL_S),
            ("vessel", VESSEL_TTL_S),
        ):
            seen = self._seen[kind]
            dead = [eid for eid, s in seen.items() if t - s > ttl]
            for eid in dead:
                del seen[eid]
                del self._rows[kind][eid]
                del self._version[kind][eid]
                self._upsert[kind].discard(eid)
                self._remove[kind].add(eid)

    def snapshot(self, kinds: set[str]) -> dict[str, Any]:
        return {
            "t": "snapshot",
            "server_time": round(time.time(), 3),
            "layers": {
                k: {"fields": FIELDS[k], "rows": list(self._rows[k].values())}
                for k in FIELDS
                if k in kinds
            },
        }

    def drain_changes(self) -> dict[str, Any]:
        layers: dict[str, Any] = {}
        for kind in FIELDS:
            up, rm = self._upsert[kind], self._remove[kind]
            if up or rm:
                rows = self._rows[kind]
                layers[kind] = {
                    "upsert": [rows[i] for i in up if i in rows],
                    "remove": sorted(rm),
                }
                self._upsert[kind], self._remove[kind] = set(), set()
        return {"t": "delta", "server_time": round(time.time(), 3), "layers": layers}

    def counts(self) -> dict[str, int]:
        return {k: len(v) for k, v in self._rows.items()}

    def get(self, kind: str, entity_id: str) -> dict[str, Any] | None:
        """One entity's live row as {field: value}, or None."""
        row = self._rows.get(kind, {}).get(entity_id)
        return dict(zip(FIELDS[kind], row, strict=True)) if row is not None else None

    def rows(self, kind: str) -> list[list[Any]]:
        """A copy of all live rows of one kind (field order: FIELDS[kind])."""
        return list(self._rows[kind].values())
