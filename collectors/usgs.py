"""USGS earthquake feed: all earthquakes, past hour."""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime
from typing import Any

import httpx

from collectors.runtime import UpstreamError
from shared.events import Event, utcnow

USGS_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson"
USGS_INTERVAL_S = 60
TIMEOUT_S = 20.0

log = logging.getLogger(__name__)


def _ms(epoch_ms: float) -> datetime:
    return datetime.fromtimestamp(epoch_ms / 1000, UTC)


def _num(v: Any) -> float | None:
    """A finite number, or None. Booleans and strings don't count."""
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        return None
    return float(v)


def _str(v: Any) -> str | None:
    return v if isinstance(v, str) else None


def _parse_feature(feat: Any, received_at: datetime) -> Event | None:
    """One feature -> event, or None if it can't be placed in time and space.
    Optional fields of the wrong type become None (the writer would reject them)."""
    if not isinstance(feat, dict):
        return None
    eid, props, geom = feat.get("id"), feat.get("properties"), feat.get("geometry")
    if not isinstance(eid, str) or not eid or not isinstance(props, dict):
        return None
    coords = geom.get("coordinates") if isinstance(geom, dict) else None
    if not isinstance(coords, list) or len(coords) < 2:
        return None
    lon, lat = _num(coords[0]), _num(coords[1])
    if lon is None or lat is None or not -180 <= lon <= 180 or not -90 <= lat <= 90:
        return None
    t = _num(props.get("time"))
    raw_updated = props.get("updated")
    updated = _num(raw_updated)
    if t is None or (raw_updated is not None and updated is None):
        return None
    try:
        observed_at = _ms(t)
        updated_iso = _ms(updated).isoformat() if updated is not None else None
    except (OverflowError, OSError, ValueError):
        return None
    return Event(
        source="usgs",
        kind="earthquake",
        entity_id=eid,
        observed_at=observed_at,
        received_at=received_at,
        lon=lon,
        lat=lat,
        attrs={
            "mag": _num(props.get("mag")),
            "place": _str(props.get("place")),
            "depth_km": _num(coords[2]) if len(coords) > 2 else None,
            "url": _str(props.get("url")),
            "updated": updated_iso,
            "magType": _str(props.get("magType")),
        },
    )


def parse_usgs(doc: Any, received_at: datetime) -> list[Event]:
    """GeoJSON feed -> events. A malformed document raises; a malformed feature
    is skipped, so one bad quake doesn't cost the whole feed."""
    if not isinstance(doc, dict) or not isinstance(doc.get("features"), list):
        raise TypeError("USGS document has no features list")
    events: list[Event] = []
    for feat in doc["features"]:
        e = _parse_feature(feat, received_at)
        if e is None:
            log.debug("skipping malformed USGS feature")
            continue
        events.append(e)
    return events


async def fetch_usgs(client: httpx.AsyncClient) -> list[Event]:
    try:
        resp = await client.get(USGS_URL, timeout=TIMEOUT_S)
        resp.raise_for_status()
        doc = resp.json()
        return parse_usgs(doc, utcnow())
    except httpx.HTTPStatusError as exc:
        raise UpstreamError(f"USGS HTTP {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise UpstreamError(f"USGS request failed: {type(exc).__name__}") from exc
    # Malformed upstream data, whatever it trips over, is the source's fault.
    except (
        ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, OSError,
    ) as exc:  # fmt: skip
        raise UpstreamError(f"USGS bad response: {type(exc).__name__}") from exc
