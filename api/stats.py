"""The "right now" numbers, from live state only (no DB on the hot path)."""

from __future__ import annotations

import json
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import shapely
from shapely.geometry import shape

from api.live_state import LiveState

REGIONS_PATH = Path(__file__).resolve().parent / "regions.geojson"
CACHE_S = 10.0
WINDOW_S = 24 * 3600.0


def load_regions(path: Path = REGIONS_PATH) -> list[tuple[str, Any]]:
    """(name, geometry) per feature; geometries are prepared for repeated tests."""
    fc = json.loads(path.read_text())
    out = []
    for f in fc["features"]:
        geom = shape(f["geometry"])
        shapely.prepare(geom)
        out.append((f["properties"]["name"], geom))
    return out


def region_counts(
    regions: list[tuple[str, Any]], lons: Any, lats: Any
) -> dict[str, int]:
    """Points inside each region, by region name."""
    x, y = np.asarray(lons, dtype=float), np.asarray(lats, dtype=float)
    return {
        name: int(shapely.contains_xy(geom, x, y).sum()) if x.size else 0
        for name, geom in regions
    }


def count_regions(
    regions: list[tuple[str, Any]], lons: Any, lats: Any
) -> list[dict[str, Any]]:
    return [
        {"name": name, "aircraft": n}
        for name, n in region_counts(regions, lons, lats).items()
    ]


class RightNow:
    def __init__(
        self, live: LiveState, regions: list[tuple[str, Any]] | None = None
    ) -> None:
        self.live = live
        self.regions = load_regions() if regions is None else regions
        self._cached: tuple[float, dict[str, Any]] | None = None

    def compute(self, now: datetime | None = None) -> dict[str, Any]:
        mono = time.monotonic()
        if self._cached and mono - self._cached[0] < CACHE_S:
            return self._cached[1]
        t_now = (now or datetime.now(UTC)).timestamp()
        planes = self.live.rows("aircraft")
        quakes = [r for r in self.live.rows("earthquake") if t_now - r[5] <= WINDOW_S]
        largest = max(
            (r for r in quakes if r[3] is not None), key=lambda r: r[3], default=None
        )
        ships = self.live.rows("vessel")
        cells = self.live.rows("fire")  # id, lon, lat, frp, n, t, t0
        by_cat = Counter(r[7] for r in ships)
        result = {
            "aircraft": len(planes),
            "earthquakes_24h": len(quakes),
            "largest_quake_24h": (
                {
                    "id": largest[0],
                    "mag": largest[3],
                    "place": largest[6],
                    "t": largest[5],
                }
                if largest
                else None
            ),
            "vessels": {"total": len(ships), "by_cat": dict(by_cat)},
            "fires": {
                "cells": len(cells),
                "detections_24h": sum(r[4] for r in cells),
                "by_region": region_counts(
                    self.regions, [r[1] for r in cells], [r[2] for r in cells]
                ),
            },
            "regions": count_regions(
                self.regions, [r[1] for r in planes], [r[2] for r in planes]
            ),
        }
        self._cached = (mono, result)
        return result
