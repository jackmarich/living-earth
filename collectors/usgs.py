"""USGS earthquake feed: all earthquakes, past hour."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from collectors.runtime import UpstreamError
from shared.events import Event, utcnow

USGS_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson"
USGS_INTERVAL_S = 60
TIMEOUT_S = 20.0


def _ms(epoch_ms: float) -> datetime:
    return datetime.fromtimestamp(epoch_ms / 1000, UTC)


def parse_usgs(doc: dict[str, Any], received_at: datetime) -> list[Event]:
    events: list[Event] = []
    for feat in doc["features"]:
        props = feat["properties"]
        lon, lat, *rest = feat["geometry"]["coordinates"]
        updated = props.get("updated")
        events.append(
            Event(
                source="usgs",
                kind="earthquake",
                entity_id=feat["id"],
                observed_at=_ms(props["time"]),
                received_at=received_at,
                lon=lon,
                lat=lat,
                attrs={
                    "mag": props.get("mag"),
                    "place": props.get("place"),
                    "depth_km": rest[0] if rest else None,
                    "url": props.get("url"),
                    "updated": _ms(updated).isoformat() if updated is not None else None,
                    "magType": props.get("magType"),
                },
            )
        )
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
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise UpstreamError(f"USGS bad response: {type(exc).__name__}") from exc
