"""The "About the data" page states numbers from web/src/pages/dataFacts.ts.
Each must equal the constant it describes, so the page cannot drift from the code."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from analytics import config
from api.live_state import (
    AIRCRAFT_TTL_S,
    EARTHQUAKE_TTL_S,
    FIRE_TTL_S,
    STORM_TTL_S,
    VESSEL_TTL_S,
)
from api.replay import REPLAY_WINDOW_S
from collectors import openwaters, tiles
from collectors.firms import FIRMS_INTERVAL_S
from collectors.gdacs import GDACS_INTERVAL_S
from collectors.usgs import USGS_INTERVAL_S
from shared.ports import load_major_ports

ROOT = Path(__file__).resolve().parents[1]
FACTS = ROOT / "web" / "src" / "pages" / "dataFacts.ts"
MIGRATIONS = ROOT / "infra" / "db" / "migrations"

_NUM = r"-?[\d_]+(?:\.\d+)?"
_SCALAR = re.compile(rf"^export const (\w+) = ({_NUM})\s*$", re.MULTILINE)
_ARRAY = re.compile(
    rf"^export const (\w+) = \[((?:\s*{_NUM}\s*,?)*)\](?: as const)?\s*$", re.MULTILINE
)
_STRINGS = re.compile(
    r"^export const (\w+) = \[((?:\s*'[^']*'\s*,?)*)\](?: as const)?\s*$", re.MULTILINE
)


def _num(s: str) -> float:
    return float(s.replace("_", ""))


@pytest.fixture(scope="module")
def facts() -> dict[str, object]:
    text = FACTS.read_text(encoding="utf-8")
    out: dict[str, object] = {m[1]: _num(m[2]) for m in _SCALAR.finditer(text)}
    for m in _ARRAY.finditer(text):
        out[m[1]] = [_num(x) for x in m[2].split(",") if x.strip()]
    for m in _STRINGS.finditer(text):
        out[m[1]] = re.findall(r"'([^']*)'", m[2])
    return out


def _retention_days(table: str, policy: str) -> float:
    sql = "\n".join(
        p.read_text(encoding="utf-8") for p in sorted(MIGRATIONS.glob("*.sql"))
    )
    m = re.search(rf"{policy}\('{table}', INTERVAL '(\d+) days?'\)", sql)
    assert m, f"no {policy} for {table}"
    return float(m[1])


def test_collector_cadences(facts):
    assert facts["USGS_POLL_S"] == USGS_INTERVAL_S
    assert facts["ADSBFI_RADIUS_NM"] == tiles.RADIUS_NM
    assert facts["ADSBFI_TIER_MIN_PLANES"] == [50, 10, 1, 0]
    assert facts["ADSBFI_TIERS_S"] == [tiles.due_interval_s(n) for n in (50, 10, 1, 0)]
    # The tier boundaries really are boundaries: one less falls into the next tier.
    assert [tiles.due_interval_s(n) for n in (49, 9)] == facts["ADSBFI_TIERS_S"][1:3]
    assert facts["OPENWATERS_TIER_MIN_SHIPS"] == [200, 1, 0]
    assert facts["OPENWATERS_TIERS_S"] == [
        openwaters.due_interval_s(n) for n in (200, 1, 0)
    ]
    assert openwaters.due_interval_s(199) == facts["OPENWATERS_TIERS_S"][1]
    assert facts["OPENWATERS_MAX_AGE_S"] == openwaters.MAX_AGE_S
    assert facts["VESSEL_STORE_EVERY_S"] == openwaters.EMIT_EVERY.total_seconds()
    assert facts["FIRMS_POLL_S"] == FIRMS_INTERVAL_S
    assert facts["GDACS_POLL_S"] == GDACS_INTERVAL_S


def test_live_view_and_storage(facts):
    assert facts["AIRCRAFT_TTL_S"] == AIRCRAFT_TTL_S
    assert facts["VESSEL_TTL_S"] == VESSEL_TTL_S
    assert facts["FIRE_TTL_S"] == FIRE_TTL_S
    assert facts["EARTHQUAKE_TTL_S"] == EARTHQUAKE_TTL_S
    assert facts["STORM_TTL_S"] == STORM_TTL_S
    assert facts["REPLAY_HOURS"] == REPLAY_WINDOW_S / 3600
    assert facts["POSITIONS_KEEP_DAYS"] == _retention_days(
        "positions", "add_retention_policy"
    )
    assert facts["POSITIONS_COMPRESS_AFTER_DAYS"] == _retention_days(
        "positions", "add_compression_policy"
    )
    assert facts["FIRES_KEEP_DAYS"] == _retention_days(
        "fire_detections", "add_retention_policy"
    )
    assert facts["FIRES_COMPRESS_AFTER_DAYS"] == _retention_days(
        "fire_detections", "add_compression_policy"
    )
    assert facts["FETCHES_KEEP_DAYS"] == _retention_days(
        "fetches", "add_retention_policy"
    )
    assert facts["PORT_COUNTS_KEEP_DAYS"] == config.PORT_COUNTS_KEEP_DAYS


ANALYTICS_NAMES = [
    "EMERGENCY_INTERVAL_S",
    "EMERGENCY_WINDOW_S",
    "EMERGENCY_MIN_SPACING_S",
    "CIRCLING_INTERVAL_S",
    "CIRCLING_WINDOW_S",
    "CIRCLING_MIN_SAMPLES",
    "CIRCLING_MAX_GAP_S",
    "CIRCLING_MIN_MEDIAN_ALT_M",
    "CIRCLING_MIN_ALT_SAMPLES",
    "CIRCLING_MIN_PATH_KM",
    "CIRCLING_MIN_RATIO",
    "PORT_INTERVAL_S",
    "PORT_STOPPED_KN",
    "PORT_RECENT_S",
    "PORT_LEARNING_H",
    "PORT_BASELINE_DAYS",
    "PORT_BASELINE_EXCLUDE_H",
    "PORT_BUSY_RATIO",
    "PORT_BUSY_MIN_EXTRA",
    "DARK_INTERVAL_S",
    "DARK_MIN_REPORTS",
    "DARK_HISTORY_S",
    "DARK_MIN_MEDIAN_KN",
    "DARK_MIN_SILENCE_S",
    "DARK_MAX_SILENCE_S",
    "DARK_PORT_CLEARANCE_KM",
    "DARK_NEIGHBOUR_KM",
    "DARK_MIN_NEIGHBOURS",
    "VESSEL_FEED_MIN_RECENT",
    "VESSEL_FEED_SLICE_S",
]


@pytest.mark.parametrize("name", ANALYTICS_NAMES)
def test_analytics_thresholds(facts, name):
    assert name in facts, f"dataFacts.ts is missing {name}"
    assert facts[name] == pytest.approx(getattr(config, name))


def test_emergency_codes_and_ports(facts):
    assert facts["EMERGENCY_CODES"] == sorted(config.EMERGENCY_CODES)
    assert facts["MAJOR_PORTS_COUNT"] == len(load_major_ports())


def test_parser_sees_the_whole_file(facts):
    """Guard against a regex that silently skips a line: every numeric export is parsed."""
    text = FACTS.read_text(encoding="utf-8")
    exported = re.findall(
        r"^export const ([A-Z][A-Z0-9_]+) = [\d\[-]", text, re.MULTILINE
    )
    assert exported and set(exported) <= set(facts)
