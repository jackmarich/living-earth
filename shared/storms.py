"""One storm's full record (tracks, cone, metadata) as served by the API and
stored in `storms.data`, and back. Live rows carry only the few FIELDS; this
is what `/api/storms/active` and `/api/entity/storm/{id}` return."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from shared.events import Event

_CORE = ("id", "lon", "lat", "t")


def storm_data(e: Event) -> dict[str, Any]:
    """`{id, lon, lat, t (epoch of the latest fix), **attrs}`; attrs include
    `updated` (ISO), `past`, `forecast`, `cone` and, for a finished storm, `ended`."""
    extra = {k: v for k, v in e.attrs.items() if k not in _CORE}
    return {
        "id": e.entity_id,
        "lon": round(e.lon, 4),
        "lat": round(e.lat, 4),
        "t": round(e.observed_at.timestamp(), 1),
        **extra,
    }


def storm_event(data: dict[str, Any], received_at: datetime) -> Event:
    """The inverse of `storm_data`, for seeding live state from Postgres."""
    return Event(
        source="gdacs",
        kind="storm",
        entity_id=str(data["id"]),
        observed_at=datetime.fromtimestamp(float(data["t"]), UTC),
        received_at=received_at,
        lon=float(data["lon"]),
        lat=float(data["lat"]),
        attrs={k: v for k, v in data.items() if k not in _CORE},
    )


def storm_updated_at(e: Event) -> datetime:
    """GDACS's last update of the storm (attr `updated`), else the fix time."""
    raw = e.attrs.get("updated")
    if isinstance(raw, str):
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            dt = None
        if dt is not None and dt.tzinfo is not None:
            return dt
    return e.observed_at
