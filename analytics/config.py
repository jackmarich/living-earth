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
