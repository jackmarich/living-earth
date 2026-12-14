"""Every detector threshold in one place. The web data page mirrors these in
web/src/pages/dataFacts.ts; a test keeps the two in sync."""

from __future__ import annotations

# Emergency squawks: the last two aircraft samples within the window both show a code.
EMERGENCY_INTERVAL_S = 60.0
EMERGENCY_WINDOW_S = 600
# The two samples must be at least this far apart: adsb.fi circles overlap, so one
# state can come back twice within seconds, and that is not a second sighting.
EMERGENCY_MIN_SPACING_S = 30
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

# Port congestion: ships stopped near a major port, against the port's own usual count.
PORT_INTERVAL_S = 900.0
PORT_STOPPED_KN = 0.5  # slower than this counts as stopped; unknown speed does not
PORT_RECENT_S = 1800  # a vessel's latest report must be this fresh
PORT_LEARNING_H = 72  # no verdict until a port has this much history
PORT_BASELINE_DAYS = 7
PORT_BASELINE_EXCLUDE_H = 6  # the latest hours are left out of the baseline
PORT_BUSY_RATIO = 1.5
PORT_BUSY_MIN_EXTRA = 10  # and at least this many above the baseline
PORT_COUNTS_KEEP_DAYS = 30
KN_MS = 0.514444  # metres per second in one knot

# Dark ships: a vessel that was under way, then went silent while its neighbours kept
# reporting (so the gap is the ship, not the receivers), away from any major port.
DARK_INTERVAL_S = 300.0
DARK_MIN_REPORTS = 6  # reports in the history window before it went quiet
DARK_HISTORY_S = 3 * 3600
DARK_MIN_MEDIAN_KN = 3.0  # median speed over that history; unknown speed does not count
DARK_MIN_SILENCE_S = 2 * 3600  # silent for at least this long...
DARK_MAX_SILENCE_S = 12 * 3600  # ...and no longer than this, then it is a lost ship
DARK_PORT_CLEARANCE_KM = (
    20.0  # last position must be farther than this from a major port
)
DARK_NEIGHBOUR_KM = 30.0
DARK_MIN_NEIGHBOURS = 3  # other vessels with a report in the last PORT_RECENT_S

# Vessel feed guard (ports and dark ships). About 35,000 ships report in a normal
# 30 minutes; fewer than this means the Open Waters feed is down or still refilling
# its tiles, and both detectors fail with VesselFeedDown: ports store no count (a 0
# would pollute the baseline), no episode is ended, and /status shows the error.
# Dark ships also need every 30-minute slice of the last DARK_MIN_SILENCE_S to have
# reached the floor, so a silence is never the feed's own outage.
VESSEL_FEED_MIN_RECENT = 5000
VESSEL_FEED_SLICE_S = 1800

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
