"""Fire detections aggregated into 0.1° grid cells for the live layer.

A cell is the rolling set of its detections that are younger than the window
(24 h): a cell's row always describes the same 24 h that a restart's seed
rebuilds from the database, and a gas flare that burns all year does not grow
without bound. Each detection is counted once, however often it is delivered.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# (epoch, lon, lat, frp)
_Det = tuple[float, float, float, float | None]


def cell_id(lat: float, lon: float) -> str:
    return f"{round(lat * 10)}:{round(lon * 10)}"


@dataclass
class _Cell:
    dets: dict[str, _Det] = field(default_factory=dict)
    sum_lon: float = 0.0
    sum_lat: float = 0.0
    frp: float | None = None
    t: float = float("-inf")
    t0: float = float("inf")

    def add(self, key: str, d: _Det) -> None:
        self.dets[key] = d
        t, lon, lat, frp = d
        self.sum_lon += lon
        self.sum_lat += lat
        if frp is not None and (self.frp is None or frp > self.frp):
            self.frp = frp
        self.t = max(self.t, t)
        self.t0 = min(self.t0, t)

    def rebuild(self) -> None:
        dets, self.dets = self.dets, {}
        self.sum_lon = self.sum_lat = 0.0
        self.frp = None
        self.t, self.t0 = float("-inf"), float("inf")
        for key, d in dets.items():
            self.add(key, d)


class FireCells:
    def __init__(self) -> None:
        self._cells: dict[str, _Cell] = {}

    def __len__(self) -> int:
        return len(self._cells)

    def ids(self) -> list[str]:
        return list(self._cells)

    def add(
        self, key: str, t: float, lon: float, lat: float, frp: float | None
    ) -> str | None:
        """Count one detection. Returns its cell id, or None if already counted."""
        cid = cell_id(lat, lon)
        cell = self._cells.get(cid)
        if cell is None:
            cell = self._cells[cid] = _Cell()
        elif key in cell.dets:
            return None
        cell.add(key, (t, lon, lat, frp))
        return cid

    def prune(self, cutoff: float) -> tuple[list[str], list[str]]:
        """Forget detections older than `cutoff` (epoch s). Returns the cells that
        changed but still hold detections, and the cells that are now empty."""
        changed: list[str] = []
        emptied: list[str] = []
        for cid, cell in list(self._cells.items()):
            if cell.t0 >= cutoff:
                continue
            if cell.t < cutoff:
                del self._cells[cid]
                emptied.append(cid)
                continue
            cell.dets = {k: d for k, d in cell.dets.items() if d[0] >= cutoff}
            cell.rebuild()
            changed.append(cid)
        return changed, emptied

    def row(self, cid: str) -> list[Any]:
        """[id, lon, lat, frp, n, t, t0]: centroid, max FRP, count, newest and oldest."""
        c = self._cells[cid]
        n = len(c.dets)
        return [
            cid, round(c.sum_lon / n, 4), round(c.sum_lat / n, 4),
            None if c.frp is None else round(c.frp, 1), n, round(c.t, 1), round(c.t0, 1),
        ]  # fmt: skip
