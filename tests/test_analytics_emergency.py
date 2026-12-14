from datetime import UTC, datetime

import pytest

from analytics import config
from analytics.emergency import emergency_hit

T = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def row(squawk="7700", callsign="BAW12"):
    return {
        "entity_id": "4ca1d2", "started_at": T, "squawk": squawk, "callsign": callsign,
        "alt_m": 9000.0, "lon": -1.5, "lat": 51.2,
    }  # fmt: skip


@pytest.mark.parametrize(
    ("code", "text"),
    [
        ("7700", "General emergency"),
        ("7600", "Radio failure"),
        ("7500", "Unlawful interference (hijack code)"),
    ],
)
def test_labels(code, text):
    hit = emergency_hit(row(code))
    assert hit.label == f"BAW12: squawk {code}, {text}"
    assert hit.details["squawk"] == code
    assert hit.details["meaning"] == text
    assert (hit.subject, hit.entity_kind, hit.entity_id) == (
        "4ca1d2",
        "aircraft",
        "4ca1d2",
    )
    assert (hit.started_at, hit.lon, hit.lat) == (T, -1.5, 51.2)


@pytest.mark.parametrize("callsign", [None, "", "  "])
def test_no_callsign_uses_icao(callsign):
    hit = emergency_hit(row(callsign=callsign))
    assert hit.label == "4ca1d2: squawk 7700, General emergency"
    assert hit.details["callsign"] is None


@pytest.mark.parametrize("code", [None, "1200"])
def test_unknown_code_is_skipped(code):
    assert emergency_hit(row(code)) is None


def test_spacing_and_feed_floor_constants():
    assert config.EMERGENCY_MIN_SPACING_S == 30
    assert config.VESSEL_FEED_MIN_RECENT == 5000
