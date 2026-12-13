"""In-memory latest state of every live entity, plus the changes since the last drain."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from api.fire_cells import FireCells
from shared.ais import ship_category
from shared.events import Event
from shared.storms import storm_data, storm_updated_at

FIELDS: dict[str, list[str]] = {
    "aircraft": ["id", "lon", "lat", "alt_m", "speed_ms", "heading_deg", "t", "callsign", "on_ground"],
    "earthquake": ["id", "lon", "lat", "mag", "depth_km", "t", "place"],
    "vessel": ["id", "lon", "lat", "speed_ms", "heading_deg", "t", "name", "cat", "flag"],
    # One row per 0.1° cell: centroid, max FRP (MW), detections, newest and oldest epochs.
    "fire": ["id", "lon", "lat", "frp", "n", "t", "t0"],
    # Latest fix of a current tropical cyclone (GDACS); tracks and cone via /api/storms/active.
    "storm": ["id", "lon", "lat", "wind_kmh", "t", "name", "alert"],
}  # fmt: skip

AIRCRAFT_TTL_S = 900.0
EARTHQUAKE_TTL_S = 24 * 3600.0
VESSEL_TTL_S = 1800.0
FIRE_TTL_S = 24 * 3600.0  # a detection counts in its cell for 24 h
STORM_TTL_S = (
    9 * 3600.0
)  # after GDACS's last update (it revises every ~6 h, sometimes late)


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


# Movers' rows from plain values (`t` in epoch seconds), shared by the live state
# and replay (api/replay.py), which builds them straight from database records.
def aircraft_row(
    eid: str, lon: float, lat: float, alt_m: float | None, speed_ms: float | None,
    heading_deg: float | None, t: float, attrs: dict[str, Any],
) -> list[Any]:  # fmt: skip
    return [
        eid, round(lon, 4), round(lat, 4), _num(alt_m, 1), _num(speed_ms, 1),
        _num(heading_deg, 1), round(t, 1),
        _text(attrs.get("callsign")), bool(attrs.get("on_ground", False)),
    ]  # fmt: skip


def vessel_row(
    eid: str, lon: float, lat: float, alt_m: float | None, speed_ms: float | None,
    heading_deg: float | None, t: float, attrs: dict[str, Any],
) -> list[Any]:  # fmt: skip
    type_code = attrs.get("type")
    if isinstance(type_code, bool) or not isinstance(type_code, int):
        type_code = None
    return [
        eid, round(lon, 4), round(lat, 4), _num(speed_ms, 1),
        _num(heading_deg, 1), round(t, 1), _text(attrs.get("name")),
        ship_category(type_code), _text(attrs.get("flag")),
    ]  # fmt: skip


def storm_row(
    eid: str, lon: float, lat: float, alt_m: float | None, speed_ms: float | None,
    heading_deg: float | None, t: float, attrs: dict[str, Any],
) -> list[Any]:  # fmt: skip
    return [
        eid, round(lon, 4), round(lat, 4), _num(attrs.get("wind_kmh"), 1),
        round(t, 1), _text(attrs.get("name")), _text(attrs.get("alert")),
    ]  # fmt: skip


MOVER_ROW = {"aircraft": aircraft_row, "vessel": vessel_row, "storm": storm_row}


def _earthquake_row(e: Event) -> list[Any]:
    a = e.attrs
    return [
        e.entity_id, round(e.lon, 4), round(e.lat, 4), _num(a.get("mag"), 2),
        _num(a.get("depth_km"), 1), round(e.observed_at.timestamp(), 1), _text(a.get("place")),
    ]  # fmt: skip


def live_row(e: Event) -> list[Any]:
    """The live row of an aircraft, earthquake, vessel or storm (field order: FIELDS)."""
    if e.kind == "earthquake":
        return _earthquake_row(e)
    return MOVER_ROW[e.kind](
        e.entity_id, e.lon, e.lat, e.alt_m, e.speed_ms, e.heading_deg,
        e.observed_at.timestamp(), e.attrs,
    )  # fmt: skip


class LiveState:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock  # epoch seconds; fires older than FIRE_TTL_S are skipped
        self._rows: dict[str, dict[str, list[Any]]] = {k: {} for k in FIELDS}
        # Version = what "newer" means: observation time, or the revision time for quakes.
        self._version: dict[str, dict[str, float]] = {k: {} for k in FIELDS}
        # Entity time used for expiry (observation time).
        self._seen: dict[str, dict[str, float]] = {k: {} for k in FIELDS}
        self._upsert: dict[str, set[str]] = {k: set() for k in FIELDS}
        self._remove: dict[str, set[str]] = {k: set() for k in FIELDS}
        # Fires aggregate many detections into one row per cell (see fire_cells.py).
        self._fires = FireCells()
        # Full storm records (tracks, cone) by id, and the version of storms that
        # ended (so a late copy of an older advisory does not bring one back).
        self._storm_data: dict[str, dict[str, Any]] = {}
        self._storm_ended: dict[str, float] = {}

    def apply(self, e: Event) -> None:
        kind = e.kind
        if kind not in FIELDS:
            return
        if not (
            math.isfinite(e.lon) and math.isfinite(e.lat)
            and -180 <= e.lon <= 180 and -90 <= e.lat <= 90
        ):  # fmt: skip
            return
        if kind == "fire":
            self._apply_fire(e)
            return
        observed = e.observed_at.timestamp()
        version = observed
        seen = observed
        if kind == "earthquake":
            version = max(observed, _updated_epoch(e) or observed)
        elif kind == "storm":
            # Newer = a later GDACS update; the TTL also counts from it.
            version = seen = max(observed, storm_updated_at(e).timestamp())
            if e.attrs.get("ended") is True:
                self._end_storm(e.entity_id, version)
                return
            # An end is stamped with the storm's last update: a record at that
            # update or newer (GDACS lists it again) brings the storm back.
            if self._storm_ended.get(e.entity_id, -math.inf) > version:
                return
        held = self._version[kind].get(e.entity_id)
        if held is not None and version < held:
            return
        eid = e.entity_id
        self._rows[kind][eid] = live_row(e)
        self._version[kind][eid] = version
        self._seen[kind][eid] = seen
        if kind == "storm":
            self._storm_ended.pop(eid, None)
            self._storm_data[eid] = storm_data(e)
        self._upsert[kind].add(eid)
        self._remove[kind].discard(eid)

    def _end_storm(self, eid: str, version: float) -> None:
        held = self._version["storm"].get(eid)
        if held is not None and version < held:
            return
        self._storm_ended[eid] = max(version, self._storm_ended.get(eid, -math.inf))
        if eid in self._rows["storm"]:
            self._drop("storm", eid)

    def _drop(self, kind: str, eid: str) -> None:
        self._seen[kind].pop(eid, None)
        del self._rows[kind][eid]
        del self._version[kind][eid]
        if kind == "storm":
            self._storm_data.pop(eid, None)
        self._upsert[kind].discard(eid)
        self._remove[kind].add(eid)

    def _apply_fire(self, e: Event) -> None:
        t = e.observed_at.timestamp()
        if t < self._clock() - FIRE_TTL_S:
            return  # would only be pruned at the next expire (the files span ~42 h)
        frp = _num(e.attrs.get("frp"), 2)
        cid = self._fires.add(e.entity_id, t, e.lon, e.lat, frp)
        if cid is not None:
            self._set_fire_row(cid)

    def _set_fire_row(self, cid: str) -> None:
        self._rows["fire"][cid] = self._fires.row(cid)
        self._upsert["fire"].add(cid)
        self._remove["fire"].discard(cid)

    def expire(self, now: datetime) -> None:
        t = now.astimezone(UTC).timestamp()
        changed, emptied = self._fires.prune(t - FIRE_TTL_S)
        for cid in changed:
            self._set_fire_row(cid)
        for cid in emptied:
            del self._rows["fire"][cid]
            self._upsert["fire"].discard(cid)
            self._remove["fire"].add(cid)
        for kind, ttl in (
            ("aircraft", AIRCRAFT_TTL_S),
            ("earthquake", EARTHQUAKE_TTL_S),
            ("vessel", VESSEL_TTL_S),
            ("storm", STORM_TTL_S),
        ):
            seen = self._seen[kind]
            for eid in [eid for eid, s in seen.items() if t - s > ttl]:
                self._drop(kind, eid)
        # An ended storm's marker outlives any copy of its advisories still in flight.
        for eid in [i for i, v in self._storm_ended.items() if t - v > STORM_TTL_S]:
            del self._storm_ended[eid]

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

    def storm(self, entity_id: str) -> dict[str, Any] | None:
        """A live storm's full record (see shared/storms.py), or None."""
        return self._storm_data.get(entity_id)

    def storms(self) -> list[dict[str, Any]]:
        """Full records of every live storm."""
        return list(self._storm_data.values())

    def rows(self, kind: str) -> list[list[Any]]:
        """A copy of all live rows of one kind (field order: FIELDS[kind])."""
        return list(self._rows[kind].values())
