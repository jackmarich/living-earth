from datetime import UTC, datetime

from analytics import config
from analytics.dark_ship import DARK_SHIP, dark_ship_hit

T = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)


def row(name="EVER GIVEN"):
    return {
        "entity_id": "235000001", "last_t": T, "name": name, "n": 8,
        "median_ms": 10 * config.KN_MS, "neighbours": 4,
        "nearest_port_m": 123456.78, "lon": -30.0, "lat": 45.0,
    }  # fmt: skip


def test_dark_ship_constants():
    assert config.DARK_INTERVAL_S == 300.0
    assert config.DARK_MIN_REPORTS == 6
    assert config.DARK_HISTORY_S == 3 * 3600
    assert config.DARK_MIN_MEDIAN_KN == 3.0
    assert config.DARK_MIN_SILENCE_S == 2 * 3600
    assert config.DARK_MAX_SILENCE_S == 12 * 3600
    assert config.DARK_PORT_CLEARANCE_KM == 20.0
    assert config.DARK_NEIGHBOUR_KM == 30.0
    assert config.DARK_MIN_NEIGHBOURS == 3
    assert (DARK_SHIP.type, DARK_SHIP.interval_s) == ("dark_ship", 300.0)


def test_hit_label_and_details_rounding():
    hit = dark_ship_hit(row())
    assert hit.label == "EVER GIVEN stopped transmitting"
    assert (hit.subject, hit.entity_kind, hit.entity_id) == (
        "235000001",
        "vessel",
        "235000001",
    )
    assert (hit.started_at, hit.lon, hit.lat) == (T, -30.0, 45.0)
    assert hit.details == {
        "last_report_at": "2026-12-13T09:00:00+00:00",
        "reports_3h": 8,
        "median_speed_kn": 10.0,
        "neighbours": 4,
        "nearest_port_km": 123.5,
        "name": "EVER GIVEN",
    }


def test_missing_name_uses_mmsi():
    for name in (None, "", "  "):
        hit = dark_ship_hit(row(name))
        assert hit.label == "MMSI 235000001 stopped transmitting"
        assert hit.details["name"] is None
