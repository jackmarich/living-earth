"""GDACS tropical cyclones (global; NHC covers only the Atlantic and E. Pacific).

Every 15 min the TC event list of the last 10 days is read; events with
`iscurrent == "true"` are live storms. GDACS answers 204 (no content) when there
are none, which is the normal case most of the year: a successful empty poll.

GDACS revises a storm about every 6 h. A Redis hash (`gdacs:storms`) remembers,
per current storm, the `datemodified` last emitted and that event, so:
- a storm whose `datemodified` is unchanged costs no geometry call and emits
  nothing (the live state keeps it 9 h after its last update);
- a storm absent from 2 successful polls in a row (no longer current, or the
  list is empty) gets one last event with `ended: true`, so the live state
  drops it at once. One missing list is treated as a glitch. The ended event
  keeps the storm's last GDACS update time, so if GDACS lists the storm again
  with the same (or a newer) `datemodified`, that record replaces the end.

The geometry (`getgeometry`) gives the track as `Point_Polygon_Point_N` features
(a small circle around each 6-hourly fix, labelled "DD/MM HH:MM UTC"; fixes
after the advisory time are the forecast), `Line_Line_N` segments (old -> new,
with a `forecast` flag but no times; used only when there are no fixes) and the
`Poly_Cones` uncertainty cone. GDACS times carry no zone; they are UTC.
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any

import httpx

from collectors.runtime import Collector, UpstreamError
from shared.events import Event, utcnow

log = logging.getLogger(__name__)

EVENTLIST_URL = "https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH"
GEOMETRY_URL = "https://www.gdacs.org/gdacsapi/api/polygons/getgeometry"
# A bare client User-Agent times out; GDACS wants a browser-like one.
USER_AGENT = "Mozilla/5.0 (compatible; living-earth/2; +https://earth.jackmarich.com)"
GDACS_INTERVAL_S = 900.0
LOOKBACK_DAYS = 10
TIMEOUT_S = 60.0
STATE_KEY = "gdacs:storms"  # eventid -> {"modified", "event": fields, "missing": n}
ENDED_AFTER_MISSING = 2  # successful polls in a row without the storm
CONE_MAX_POINTS = 200

_FIX_LABEL = re.compile(r"(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})")
_ALERTS = {"green": "Green", "orange": "Orange", "red": "Red"}

TrackPoint = list[Any]  # [lon, lat, epoch | None, wind_kmh | None]


def _gdacs_time(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _finite(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, int | float):
        return None
    return float(v) if math.isfinite(v) else None


def _lonlat(c: Any) -> tuple[float, float] | None:
    if not isinstance(c, list | tuple) or len(c) < 2:
        return None
    lon, lat = _finite(c[0]), _finite(c[1])
    if lon is None or lat is None or not -180 <= lon <= 180 or not -90 <= lat <= 90:
        return None
    return lon, lat


def _fix_time(props: dict[str, Any], ref: datetime | None) -> datetime | None:
    """A fix's time from its label "DD/MM HH:MM UTC" (or key "MMDDHHMM"); the
    year comes from the advisory time, allowing for a track across New Year."""
    m = _FIX_LABEL.search(str(props.get("polygonlabel") or ""))
    key = str(props.get("key") or "")
    if m:
        day, month, hour, minute = (int(x) for x in m.groups())
    elif len(key) == 8 and key.isdigit():
        month, day, hour, minute = (int(key[i : i + 2]) for i in range(0, 8, 2))
    else:
        return None
    ref = ref or utcnow()
    try:
        t = datetime(ref.year, month, day, hour, minute, tzinfo=UTC)
    except ValueError:
        return None
    if t - ref > timedelta(days=180):
        t = t.replace(year=t.year - 1)
    elif ref - t > timedelta(days=180):
        t = t.replace(year=t.year + 1)
    return t


def _ring_centre(ring: Any) -> tuple[float, float] | None:
    """Centre of a fix's small circle (its bounding box; it may cross 180°)."""
    pts = [p for p in (_lonlat(c) for c in ring or []) if p is not None]
    if not pts:
        return None
    lons = [p[0] for p in pts]
    if max(lons) - min(lons) > 180:
        lons = [x + 360 if x < 0 else x for x in lons]
    lon = (min(lons) + max(lons)) / 2
    lon = lon - 360 if lon > 180 else lon
    lats = [p[1] for p in pts]
    return round(lon, 3), round((min(lats) + max(lats)) / 2, 3)


def simplify_ring(
    ring: list[Any], max_points: int = CONE_MAX_POINTS
) -> list[list[float]]:
    """A closed ring of at most `max_points` [lon, lat] (every k-th vertex), 3 dp."""
    pts = [[round(p[0], 3), round(p[1], 3)] for p in (_lonlat(c) for c in ring) if p]
    if len(pts) < 2:
        return pts
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    if len(pts) > max_points:
        step = math.ceil((len(pts) - 1) / (max_points - 1))
        pts = pts[:-1:step] + [pts[0]]
    return pts


def _chain(
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
) -> list[TrackPoint]:
    """Line segments (old -> new, unordered) joined into one path."""
    if not segments:
        return []
    nxt = {a: b for a, b in segments}
    ends = {b for _, b in segments}
    starts = [a for a, _ in segments if a not in ends] or [segments[0][0]]
    path: list[tuple[float, float]] = []
    seen: set[tuple[float, float]] = set()
    for start in starts:  # one start normally; a broken track just concatenates
        p: tuple[float, float] | None = start
        while p is not None and p not in seen:
            seen.add(p)
            path.append(p)
            p = nxt.get(p)
    return [[lon, lat, None, None] for lon, lat in path]


@dataclass
class Geometry:
    past: list[TrackPoint]
    forecast: list[TrackPoint]
    cone: list[list[float]] | None


def parse_geometry(body: Any, advisory: datetime | None) -> Geometry:
    """Past and forecast tracks ([lon, lat, epoch|None, wind_kmh|None], oldest
    first) and the cone's outer ring from a `getgeometry` FeatureCollection."""
    feats = body.get("features") if isinstance(body, dict) else None
    if not isinstance(feats, list):
        return Geometry([], [], None)
    fixes: list[tuple[datetime, float, float]] = []
    lines: dict[bool, list[tuple[tuple[float, float], tuple[float, float]]]] = {
        False: [],
        True: [],
    }
    cone: list[list[float]] | None = None
    for f in feats:
        if not isinstance(f, dict):
            continue
        props = f.get("properties")
        geom = f.get("geometry")
        if not isinstance(props, dict) or not isinstance(geom, dict):
            continue
        cls = str(props.get("Class") or "")
        coords = geom.get("coordinates")
        if cls.startswith("Point_Poly") and geom.get("type") == "Polygon" and coords:
            centre = _ring_centre(coords[0])
            t = _fix_time(props, advisory)
            if centre and t:
                fixes.append((t, *centre))
        elif cls.startswith("Line_") and geom.get("type") == "LineString":
            pts = [p for p in (_lonlat(c) for c in coords or []) if p]
            for a, b in pairwise(pts):
                lines[props.get("forecast") is True].append((a, b))
        elif cls == "Poly_Cones" and coords:
            rings = (
                [coords[0]]
                if geom.get("type") == "Polygon"
                else [poly[0] for poly in coords if poly]
                if geom.get("type") == "MultiPolygon"
                else []
            )
            if rings:
                cone = simplify_ring(max(rings, key=len)) or None
    if fixes:
        fixes.sort()
        past = [[lon, lat, t.timestamp(), None] for t, lon, lat in fixes
                if advisory is None or t <= advisory]  # fmt: skip
        forecast = [[lon, lat, t.timestamp(), None] for t, lon, lat in fixes
                    if advisory is not None and t > advisory]  # fmt: skip
        return Geometry(past, forecast, cone)
    return Geometry(_chain(lines[False]), _chain(lines[True]), cone)


def _wind_kmh(sev: Any) -> float | None:
    if not isinstance(sev, dict):
        return None
    v = _finite(sev.get("severity"))
    unit = str(sev.get("severityunit") or "km/h").lower()
    if v is None:
        return None
    if unit.startswith("km"):
        return round(v, 1)
    if unit in ("kt", "kts", "knots"):
        return round(v * 1.852, 1)
    return None


def _countries(p: dict[str, Any]) -> list[str]:
    raw = p.get("country")
    if isinstance(raw, str) and raw.strip():
        return [c.strip() for c in raw.split(",") if c.strip()]
    listed = p.get("affectedcountries")
    if isinstance(listed, list):
        return [c["countryname"] for c in listed
                if isinstance(c, dict) and isinstance(c.get("countryname"), str)]  # fmt: skip
    return []


def _storm_event(item: dict[str, Any], geom: Geometry, now: datetime) -> Event | None:
    p = item["props"]
    todate = _gdacs_time(p.get("todate"))
    if geom.past and geom.past[-1][2] is not None:
        lon, lat = geom.past[-1][0], geom.past[-1][1]
        observed = datetime.fromtimestamp(geom.past[-1][2], UTC)
    elif geom.past:
        lon, lat = geom.past[-1][0], geom.past[-1][1]
        observed = todate or now
    elif item["point"] is not None:
        lon, lat = item["point"]
        observed = todate or now
    else:
        return None
    url = p.get("url")
    alert = _ALERTS.get(str(p.get("alertlevel") or "").lower())
    modified = _gdacs_time(p.get("datemodified"))
    sev = p.get("severitydata")
    return Event(
        source="gdacs",
        kind="storm",
        entity_id=item["id"],
        observed_at=observed,
        received_at=now,
        lon=lon,
        lat=lat,
        attrs={
            "name": str(p.get("eventname") or p.get("name") or item["id"]),
            "alert": alert,
            "wind_kmh": _wind_kmh(sev),
            "category": sev.get("severitytext") if isinstance(sev, dict) else None,
            "countries": _countries(p),
            "url": url.get("report") if isinstance(url, dict) else None,
            "episode": item["episode"],
            "updated": (modified or now).isoformat(),
            "past": geom.past,
            "forecast": geom.forecast,
            "cone": geom.cone,
        },
    )


def _current(body: Any) -> dict[str, dict[str, Any]]:
    """Current TC events by id (the latest episode of each)."""
    feats = body.get("features") if isinstance(body, dict) else None
    if not isinstance(feats, list):
        raise UpstreamError("GDACS event list: no features")
    out: dict[str, dict[str, Any]] = {}
    for f in feats:
        p = f.get("properties") if isinstance(f, dict) else None
        if not isinstance(p, dict) or str(p.get("iscurrent")).lower() != "true":
            continue
        if str(p.get("eventtype") or "TC") != "TC" or p.get("eventid") is None:
            continue
        episode = p.get("episodeid")
        episode = (
            episode
            if isinstance(episode, int) and not isinstance(episode, bool)
            else None
        )
        geom = f.get("geometry")
        point = _lonlat(geom.get("coordinates")) if isinstance(geom, dict) else None
        eid = str(p["eventid"])
        held = out.get(eid)
        if held is None or (episode or 0) >= (held["episode"] or 0):
            out[eid] = {"id": eid, "episode": episode, "props": p, "point": point}
    return out


async def _get(
    client: httpx.AsyncClient, url: str, params: dict[str, Any], what: str
) -> Any:
    """GET JSON; None for 204 (no content)."""
    try:
        resp = await client.get(
            url, params=params, timeout=TIMEOUT_S, headers={"User-Agent": USER_AGENT}
        )
        if resp.status_code == 204:
            return None
        resp.raise_for_status()
        return resp.json() if resp.content.strip() else None
    except httpx.HTTPStatusError as exc:
        raise UpstreamError(f"GDACS {what} HTTP {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise UpstreamError(
            f"GDACS {what} request failed: {type(exc).__name__}"
        ) from exc
    except ValueError as exc:
        raise UpstreamError(f"GDACS {what}: bad JSON") from exc


def _text(v: bytes | str) -> str:
    return v.decode() if isinstance(v, bytes) else v


def _held(raw: dict[Any, Any]) -> dict[str, dict[str, Any]]:
    """The remembered storms; an unreadable entry is treated as unknown."""
    out: dict[str, dict[str, Any]] = {}
    for k, v in raw.items():
        try:
            entry = json.loads(_text(v))
        except ValueError:
            continue
        if isinstance(entry, dict):
            out[_text(k)] = entry
    return out


def make_collector(
    client: httpx.AsyncClient, redis: Any, *, clock: Any = utcnow
) -> Collector:
    """State is written only after every request of the poll succeeded, so a
    failed poll is simply repeated."""

    async def fetch() -> list[Event]:
        now = clock()
        today = now.astimezone(UTC).date()
        body = await _get(
            client,
            EVENTLIST_URL,
            {
                "eventlist": "TC",
                "fromdate": (today - timedelta(days=LOOKBACK_DAYS)).isoformat(),
                "todate": today.isoformat(),
            },
            "event list",
        )
        current = {} if body is None else _current(body)
        held = _held(await redis.hgetall(STATE_KEY))
        out: list[Event] = []
        keep: dict[str, str] = {}
        for eid, item in current.items():
            modified = str(item["props"].get("datemodified") or "")
            prev = held.get(eid)
            if prev is not None and modified and prev.get("modified") == modified:
                if prev.get("missing"):  # back after a glitch: reset the count
                    keep[eid] = json.dumps({**prev, "missing": 0})
                continue
            params = {"eventtype": "TC", "eventid": eid}
            if item["episode"] is not None:
                params["episodeid"] = item["episode"]
            raw = await _get(client, GEOMETRY_URL, params, "geometry")
            advisory = _gdacs_time(item["props"].get("todate"))
            e = _storm_event(item, parse_geometry(raw, advisory), now)
            if e is None:
                log.warning("GDACS storm %s has no position; skipped", eid)
                continue
            out.append(e)
            keep[eid] = json.dumps({"modified": modified, "event": e.to_fields()})
        gone: list[str] = []
        for eid, prev in held.items():
            if eid in current:
                continue
            missing = int(prev.get("missing") or 0) + 1
            if missing < ENDED_AFTER_MISSING:
                keep[eid] = json.dumps({**prev, "missing": missing})
                continue
            gone.append(eid)
            try:
                last = Event.from_fields(prev["event"])
            except (KeyError, TypeError, ValueError):
                continue
            # `updated` stays the last datemodified (see the module docstring).
            attrs = {**last.attrs, "ended": True}
            out.append(replace(last, received_at=now, attrs=attrs))
        async with redis.pipeline(transaction=True) as pipe:
            if keep:
                pipe.hset(STATE_KEY, mapping=keep)
            if gone:
                pipe.hdel(STATE_KEY, *gone)
            await pipe.execute()
        return out

    return "gdacs", fetch, lambda: GDACS_INTERVAL_S
