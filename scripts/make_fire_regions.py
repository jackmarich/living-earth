"""Generate api/fire_regions.geojson: rough continent-level boxes, first match wins.

Usage: python scripts/make_fire_regions.py api/fire_regions.geojson
"""

import json
import sys

import shapely
from shapely.geometry import Polygon, mapping


def box(w, s, e, n):
    return [[w, s], [e, s], [e, n], [w, n], [w, s]]


def poly(*pts):
    pts = list(pts)
    return pts + [pts[0]]


REGIONS = [
    (
        "Middle East",
        [
            # Arabia, Levant, Iraq, Iran; the west edge follows the Red Sea from Aqaba to Bab-el-Mandeb
            poly(
                [43.3, 12.0],
                [61.5, 12.0],
                [61.5, 38.5],
                [34.0, 38.5],
                [34.0, 31.3],
                [34.9, 29.4],
            ),
            box(26.0, 36.0, 50.0, 42.1),  # Anatolia and the Caucasus
        ],
    ),
    ("South Asia", [box(60.0, 5.0, 92.3, 37.0), box(92.3, 26.8, 96.2, 29.5)]),
    (
        "Russia & Central Asia",
        [
            box(46.0, 35.0, 87.0, 55.0),  # Central Asia (and Xinjiang's west)
            box(40.0, 50.0, 180.0, 82.0),
            box(40.0, 41.0, 46.0, 50.0),
            box(30.0, 52.0, 40.0, 82.0),
            box(28.2, 56.2, 30.0, 60.0),
            box(-180.0, 64.0, -168.0, 72.0),  # Chukotka east of the antimeridian
        ],
    ),
    (
        "East Asia",
        [
            box(98.5, 21.5, 146.0, 50.0),
            box(87.0, 36.0, 98.5, 50.0),
            box(92.3, 28.6, 98.5, 36.0),
            box(108.5, 18.0, 111.5, 20.5),  # Hainan
        ],
    ),
    ("Southeast Asia", [box(92.3, -11.0, 141.0, 21.5), box(92.3, 21.5, 98.5, 28.6)]),
    (
        "Africa",
        [
            box(-20.0, -36.0, 52.0, 34.5),
            box(-18.0, 34.5, -1.0, 35.95),  # northern Morocco, short of Spain
            box(-1.0, 34.5, 11.5, 37.4),  # Algerian and Tunisian coast
        ],
    ),
    (
        "Europe",
        [box(-25.0, 34.5, 40.0, 72.0), box(-32.0, 36.5, -24.0, 40.0)],
    ),  # + Azores
    (
        "Central America & Caribbean",
        [
            box(-92.3, 7.0, -77.2, 18.5),  # Guatemala to Panama
            box(-86.0, 12.5, -59.0, 23.5),  # Greater and Lesser Antilles
            box(-79.5, 20.9, -72.0, 27.5),  # Bahamas
        ],
    ),
    (
        "Australia & Oceania",
        [
            box(110.0, -50.0, 180.0, -11.0),
            box(141.0, -11.0, 180.0, 20.0),
            box(-180.0, -50.0, -130.0, 30.0),  # Polynesia and Hawaii
        ],
    ),
    ("North America", [box(-170.0, 50.0, -50.0, 84.0), box(-128.0, 14.0, -50.0, 50.0)]),
    ("South America", [box(-92.0, -56.0, -34.0, 13.0)]),
]


def geometry(rings):
    """One valid geometry per region: overlapping parts are merged."""
    merged = shapely.union_all([Polygon(r) for r in rings])
    return mapping(shapely.orient_polygons(merged))


fc = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "properties": {"name": n}, "geometry": geometry(rings)}
        for n, rings in REGIONS
    ],
}
with open(sys.argv[1], "w") as f:
    json.dump(fc, f, separators=(",", ":"))
