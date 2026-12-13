"""AIS ship-type helpers shared by the API and its tests."""

from __future__ import annotations


def ship_category(type_code: int | None) -> str:
    """A short category for an AIS ship-type code (ITU-R M.1371 table)."""
    if type_code is None:
        return "other"
    if 70 <= type_code <= 79:
        return "cargo"
    if 80 <= type_code <= 89:
        return "tanker"
    if 60 <= type_code <= 69:
        return "passenger"
    if type_code == 30:
        return "fishing"
    if type_code in (31, 32, 52):
        return "tug"
    if type_code in (36, 37):
        return "pleasure"
    if 40 <= type_code <= 49:
        return "highspeed"
    return "other"
