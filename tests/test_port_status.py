from datetime import UTC, datetime, timedelta

from analytics import config
from analytics.ports import PORTS
from shared.ports import load_major_ports, port_status

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def test_constants():
    assert config.PORT_INTERVAL_S == 900.0
    assert config.PORT_STOPPED_KN == 0.5
    assert config.PORT_RECENT_S == 1800
    assert config.PORT_LEARNING_H == 72
    assert config.PORT_BASELINE_DAYS == 7
    assert config.PORT_BASELINE_EXCLUDE_H == 6
    assert config.PORT_BUSY_RATIO == 1.5
    assert config.PORT_BUSY_MIN_EXTRA == 10
    assert config.PORT_COUNTS_KEEP_DAYS == 30
    assert (PORTS.type, PORTS.interval_s) == ("port_congestion", 900.0)


def test_no_history():
    assert port_status(30, 20.0, None, NOW) == ("learning", None)


def test_young_history():
    first = NOW - timedelta(hours=71)
    assert port_status(30, 20.0, first, NOW) == (
        "learning",
        first + timedelta(hours=72),
    )


def test_no_baseline():
    assert port_status(30, None, NOW - timedelta(hours=73), NOW) == ("learning", None)


def test_thresholds():
    first = NOW - timedelta(hours=100)

    def s(n, b):
        return port_status(n, b, first, NOW)

    assert s(29, 20.0) == ("normal", None)
    assert s(30, 20.0) == ("busy", None)
    assert s(13, 4.0) == ("normal", None)
    assert s(14, 4.0) == ("busy", None)
    assert s(59, 40.0) == ("normal", None)
    assert s(60, 40.0) == ("busy", None)
    assert s(None, 20.0) == ("normal", None)


def test_load_major_ports_cached():
    ports = load_major_ports()
    assert len(ports) == 55
    assert ports is load_major_ports()
    p = next(p for p in ports if p.code == "NLRTM")
    assert p.radius_km == 35


def test_shared_constants_match_config():
    from shared import ports

    assert ports.LEARNING_H == config.PORT_LEARNING_H
    assert ports.BUSY_RATIO == config.PORT_BUSY_RATIO
    assert ports.BUSY_MIN_EXTRA == config.PORT_BUSY_MIN_EXTRA
    assert ports.BASELINE_DAYS == config.PORT_BASELINE_DAYS
    assert ports.BASELINE_EXCLUDE_H == config.PORT_BASELINE_EXCLUDE_H
    assert str(config.PORT_BASELINE_DAYS) in ports.PORT_BASELINE_SQL
