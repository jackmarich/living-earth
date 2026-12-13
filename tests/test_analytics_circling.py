from datetime import UTC, datetime

from analytics import config
from analytics.circling import CIRCLING, circling_hit

T = datetime(2026, 12, 13, 11, 30, tzinfo=UTC)


def row(callsign="RCH123"):
    return {
        "entity_id": "ae1234", "started_at": T, "callsign": callsign,
        "path_m": 70412.34, "spread_m": 8003.9, "n": 24, "median_alt_m": 3000.4,
        "lon": 12.5, "lat": 41.9,
    }  # fmt: skip


def test_circling_constants():
    assert config.CIRCLING_INTERVAL_S == 120.0
    assert config.CIRCLING_WINDOW_S == 1800
    assert config.CIRCLING_MIN_SAMPLES == 8
    assert config.CIRCLING_MAX_GAP_S == 360
    assert config.CIRCLING_MIN_MEDIAN_ALT_M == 457.2
    assert config.CIRCLING_MIN_ALT_SAMPLES == 4
    assert config.CIRCLING_MIN_PATH_KM == 40.0
    assert config.CIRCLING_MIN_RATIO == 4.0
    assert (CIRCLING.type, CIRCLING.interval_s) == ("circling", 120.0)


def test_hit_rounding_and_label():
    hit = circling_hit(row())
    assert hit.label == "RCH123 circling"
    assert (hit.subject, hit.entity_kind, hit.entity_id) == (
        "ae1234",
        "aircraft",
        "ae1234",
    )
    assert (hit.started_at, hit.lon, hit.lat) == (T, 12.5, 41.9)
    assert hit.details == {
        "path_km": 70.4, "radius_km": 8.0, "window_min": 30, "samples": 24,
        "median_alt_m": 3000, "callsign": "RCH123",
    }  # fmt: skip


def test_no_callsign_uses_icao():
    for cs in (None, "", "  "):
        hit = circling_hit(row(cs))
        assert hit.label == "ae1234 circling"
        assert hit.details["callsign"] is None
