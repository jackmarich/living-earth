"""NASA FIRMS active fires: the public 24 h VIIRS CSVs of NOAA-20 and NOAA-21.

Each file holds every detection of the last 24 h (~90k rows, ~7.5 MB) and is
re-served whole on every poll, so detections are de-duplicated here: a Redis set
per acquisition day (`firms:seen:YYYY-MM-DD`, expiring 48 h after that day ends)
remembers every detection key already emitted. Each detection becomes exactly
one event.

Conditional GET (`If-None-Match` / `If-Modified-Since`) is sent, but FIRMS
answered 200 to it when checked on 2026-12-13, so an unchanged ETag (or
Last-Modified) on a 200 also counts as "no change" and the file is not parsed.

Despite the name, a file spans up to ~42 h of acquisitions (measured
2026-12-13), oldest first. A first poll (or one after a long outage) finds
~150k new detections. To keep the collectors process small, one poll emits at
most `max_events`, newest first; the rest is emitted by follow-up polls a
minute apart. A file's validators are kept only
once it has been fully emitted, so an interrupted file is downloaded again.
"""

from __future__ import annotations

import csv
import io
import logging
import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from collectors.runtime import Collector, UpstreamError
from shared.events import Event, utcnow

log = logging.getLogger(__name__)

URLS = (
    "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Global_24h.csv",
    "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-21-viirs-c2/csv/J2_VIIRS_C2_Global_24h.csv",
)
USER_AGENT = "living-earth/2 (+https://earth.jackmarich.com)"
FIRMS_INTERVAL_S = 900.0
BACKLOG_INTERVAL_S = 60.0
MAX_EVENTS_PER_POLL = 20_000
TIMEOUT_S = 60.0
SEEN_KEY = "firms:seen:{day}"
SEEN_TTL = timedelta(hours=48)  # after the end of the acquisition day
CHUNK = 5000  # detection keys checked against Redis per round trip

REQUIRED = ("latitude", "longitude", "acq_date", "acq_time", "satellite", "confidence")
CONFIDENCE = {"n": "nominal", "nominal": "nominal", "h": "high", "high": "high"}
LOW = {"l", "low"}


def detection_key(
    satellite: str, acq_date: str, acq_time: str, lat: float, lon: float
) -> str:
    return f"{satellite}|{acq_date}{acq_time}|{lat:.5f}|{lon:.5f}"


def _float(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _detection(row: dict[str, Any], received_at: datetime) -> Event | None:
    """One CSV row -> event, or None if it is low confidence or malformed."""
    conf = (row.get("confidence") or "").strip().lower()
    if conf in LOW or conf not in CONFIDENCE:
        return None
    lat, lon = _float(row.get("latitude")), _float(row.get("longitude"))
    if lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        return None
    acq_date = (row.get("acq_date") or "").strip()
    acq_time = (row.get("acq_time") or "").strip().zfill(4)
    satellite = (row.get("satellite") or "").strip()
    if not acq_time.isdigit() or len(acq_time) != 4 or not satellite:
        return None
    try:
        observed_at = datetime.strptime(acq_date + acq_time, "%Y-%m-%d%H%M").replace(
            tzinfo=UTC
        )
    except ValueError:
        return None
    daynight = (row.get("daynight") or "").strip() or None
    return Event(
        source="firms",
        kind="fire",
        entity_id=detection_key(satellite, acq_date, acq_time, lat, lon),
        observed_at=observed_at,
        received_at=received_at,
        lon=lon,
        lat=lat,
        attrs={
            "frp": _float(row.get("frp")),
            "bright_ti4": _float(row.get("bright_ti4")),
            "confidence": CONFIDENCE[conf],
            "satellite": satellite,
            "daynight": daynight,
        },
    )


def iter_detections(
    text: str, received_at: datetime, *, newest_first: bool = False
) -> Iterator[Event]:
    """Lazily parse a FIRMS VIIRS CSV. A missing column raises ValueError (the
    whole file is wrong); a bad row is skipped. The files list detections oldest
    first; `newest_first` walks the lines backwards (no quoted newlines in FIRMS)."""
    lines: Any = io.StringIO(text)
    header = next(csv.reader([lines.readline()]), [])
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise ValueError(f"FIRMS CSV lacks columns: {', '.join(missing)}")
    if newest_first:
        lines = reversed(lines.read().splitlines())
    for row in csv.DictReader(lines, fieldnames=header):
        e = _detection(row, received_at)
        if e is not None:
            yield e


def parse_csv(text: str, received_at: datetime) -> list[Event]:
    return list(iter_detections(text, received_at))


def _seen_key(e: Event) -> str:
    return SEEN_KEY.format(day=f"{e.observed_at:%Y-%m-%d}")


def _seen_expiry(day_key: str) -> int:
    day = datetime.strptime(day_key.rsplit(":", 1)[1], "%Y-%m-%d").replace(tzinfo=UTC)
    return int((day + timedelta(days=1) + SEEN_TTL).timestamp())


async def _unseen(redis: Any, events: list[Event]) -> list[Event]:
    """The events whose detection key is in no seen set."""
    by_day: dict[str, list[int]] = {}
    for i, e in enumerate(events):
        by_day.setdefault(_seen_key(e), []).append(i)
    fresh = [True] * len(events)
    for day, idx in by_day.items():
        hits = await redis.smismember(day, [events[i].entity_id for i in idx])
        for i, hit in zip(idx, hits, strict=True):
            if hit:
                fresh[i] = False
    return [e for e, f in zip(events, fresh, strict=True) if f]


async def _mark_seen(redis: Any, events: list[Event]) -> None:
    by_day: dict[str, list[str]] = {}
    for e in events:
        by_day.setdefault(_seen_key(e), []).append(e.entity_id)
    async with redis.pipeline(transaction=False) as pipe:
        for day, keys in by_day.items():
            for i in range(0, len(keys), CHUNK):
                pipe.sadd(day, *keys[i : i + CHUNK])
            pipe.expireat(day, _seen_expiry(day))
        await pipe.execute()


@dataclass
class _Validators:
    etag: str | None = None
    last_modified: str | None = None

    def headers(self) -> dict[str, str]:
        h: dict[str, str] = {}
        if self.etag:
            h["If-None-Match"] = self.etag
        if self.last_modified:
            h["If-Modified-Since"] = self.last_modified
        return h

    def same_as(self, other: _Validators) -> bool:
        if self.etag and other.etag:
            return self.etag == other.etag
        return bool(self.last_modified) and self.last_modified == other.last_modified


@dataclass
class _Download:
    url: str
    validators: _Validators
    text: str | None  # None: unchanged since the last fully emitted copy


async def _download(
    client: httpx.AsyncClient, url: str, known: _Validators
) -> _Download:
    try:
        resp = await client.get(
            url,
            timeout=TIMEOUT_S,
            headers={"User-Agent": USER_AGENT, **known.headers()},
        )
        if resp.status_code == 304:
            return _Download(url, known, None)
        resp.raise_for_status()
        got = _Validators(resp.headers.get("etag"), resp.headers.get("last-modified"))
        if known.same_as(got):
            return _Download(url, known, None)
        return _Download(url, got, resp.text)
    except httpx.HTTPStatusError as exc:
        raise UpstreamError(f"FIRMS HTTP {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise UpstreamError(f"FIRMS request failed: {type(exc).__name__}") from exc


@dataclass
class _State:
    validators: dict[str, _Validators] = field(default_factory=dict)
    backlog: bool = False


def make_collector(
    client: httpx.AsyncClient, redis: Any, *, max_events: int = MAX_EVENTS_PER_POLL
) -> Collector:
    """One poll = both files. Nothing is marked seen and no validators are kept
    unless the whole poll succeeds, so a failed poll loses no detection."""
    state = _State()

    async def fetch() -> list[Event]:
        try:
            return await _poll()
        except UpstreamError:
            # Back to the normal cadence (run_polling backs off from it), so a
            # failing FIRMS is not downloaded again every minute.
            state.backlog = False
            raise

    async def _poll() -> list[Event]:
        downloads = [
            await _download(client, url, state.validators.get(url, _Validators()))
            for url in URLS
        ]
        now = utcnow()
        out: list[Event] = []
        complete: list[_Download] = []
        capped = False
        for d in downloads:
            if d.text is None:
                continue
            if capped:
                break
            try:
                # Newest first: a capped first poll shows the freshest fires at once.
                rows = iter_detections(d.text, now, newest_first=True)
                while True:
                    chunk = [e for _, e in zip(range(CHUNK), rows, strict=False)]
                    if not chunk:
                        break
                    out += await _unseen(redis, chunk)
                    if len(out) >= max_events:
                        capped = True
                        del out[max_events:]
                        break
            except (ValueError, csv.Error) as exc:
                raise UpstreamError(f"FIRMS bad CSV: {exc}") from exc
            if not capped:
                complete.append(d)
        if out:
            await _mark_seen(redis, out)
        for d in complete:
            state.validators[d.url] = d.validators
        state.backlog = capped
        return out

    def interval() -> float:
        return BACKLOG_INTERVAL_S if state.backlog else FIRMS_INTERVAL_S

    return "firms", fetch, interval
