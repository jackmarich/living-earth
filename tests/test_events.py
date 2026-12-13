from datetime import UTC, datetime

import pytest

from shared.events import Event, utcnow


def full() -> Event:
    return Event(
        source="opensky",
        kind="aircraft",
        entity_id="abc123",
        observed_at=datetime(2026, 12, 12, 1, 2, 3, 456000, tzinfo=UTC),
        received_at=utcnow(),
        lon=-179.5,
        lat=12.25,
        alt_m=10668.0,
        speed_ms=230.5,
        heading_deg=0.0,
        attrs={"callsign": "UAL1", "n": [1, 2], "ü": None},
    )


def test_roundtrip_full():
    e = full()
    assert Event.from_fields(e.to_fields()) == e


def test_roundtrip_none_motion():
    e = Event(
        source="usgs",
        kind="earthquake",
        entity_id="us1",
        observed_at=utcnow(),
        received_at=utcnow(),
        lon=1.0,
        lat=2.0,
        alt_m=None,
        speed_ms=None,
        heading_deg=None,
    )
    back = Event.from_fields(e.to_fields())
    assert back.alt_m is None and back.speed_ms is None and back.heading_deg is None
    assert back == e and back.attrs == {}


def test_fields_are_strings():
    f = full().to_fields()
    assert all(isinstance(k, str) and isinstance(v, str) for k, v in f.items())
    assert f["observed_at"].endswith("+00:00")


def test_from_bytes():
    e = full()
    raw = {k.encode(): v.encode() for k, v in e.to_fields().items()}
    assert Event.from_fields(raw) == e


def test_naive_datetime_rejected():
    with pytest.raises(ValueError):
        Event(
            source="usgs",
            kind="earthquake",
            entity_id="x",
            observed_at=datetime(2026, 1, 1),
            received_at=utcnow(),
            lon=0.0,
            lat=0.0,
        )
