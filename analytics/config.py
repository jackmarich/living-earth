"""Every detector threshold in one place. The web data page mirrors these in
web/src/pages/dataFacts.ts; a test keeps the two in sync."""

from __future__ import annotations

# Emergency squawks: the last two aircraft samples within the window both show a code.
EMERGENCY_INTERVAL_S = 60.0
EMERGENCY_WINDOW_S = 600
EMERGENCY_CODES = {
    "7500": "Unlawful interference (hijack code)",
    "7600": "Radio failure",
    "7700": "General emergency",
}

# Circling / loitering aircraft: lots of path flown inside a small area, at altitude.
CIRCLING_INTERVAL_S = 120.0
CIRCLING_WINDOW_S = 1800
CIRCLING_MIN_SAMPLES = 8
CIRCLING_MAX_GAP_S = 360  # no hole longer than this between consecutive samples
CIRCLING_MIN_MEDIAN_ALT_M = 457.2  # 1,500 ft; null altitudes are ignored
CIRCLING_MIN_ALT_SAMPLES = 4  # how many samples must carry an altitude
CIRCLING_MIN_PATH_KM = 40.0
CIRCLING_MIN_RATIO = 4.0  # path flown / farthest distance from the first sample

# Episode reconciliation (analytics/episodes.py).
# An active episode with no hit ends once it has gone this fraction of a detector
# interval without being updated.
END_GRACE_FRACTION = 0.5
# An episode that ended less than this many intervals ago is reopened, not replaced.
REOPEN_INTERVALS = 2

# Per-detector SQL statement_timeout, in seconds.
STATEMENT_TIMEOUT_S = {
    "emergency": 10,
    "circling": 30,
    "dark_ship": 60,
    "port_congestion": 30,
}
