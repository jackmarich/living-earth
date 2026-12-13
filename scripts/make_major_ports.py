"""Build shared/major_ports.json: the major ports watched for congestion.

Usage: python scripts/make_major_ports.py path/to/code-list.csv

Input is the UN/LOCODE code list (UNECE), as republished in CSV at
github.com/datasets/un-locode (data/code-list.csv). The list below is curated
by hand: (UN/LOCODE, display name, radius_km). Many famous codes (CNSHA,
CNNGB, AEJEA ...) have no coordinates in UN/LOCODE, so each entry is the
port-specific code that does. The script exits non-zero if a code is missing,
marked for deletion, has no coordinates, or if two circles overlap; it never
falls back silently.
"""

import csv
import json
import math
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "shared" / "major_ports.json"

CURATED: list[tuple[str, str, int]] = [
    # Asia
    ("CNSHG", "Shanghai (Yangshan)", 20), ("CNNBG", "Ningbo-Zhoushan", 20),
    ("CNYTN", "Shenzhen (Yantian)", 15), ("CNQIN", "Qingdao", 20),
    ("CNTXG", "Tianjin", 20), ("HKHKG", "Hong Kong", 15), ("SGSIN", "Singapore", 25),
    ("MYPKG", "Port Klang", 15), ("KRPUS", "Busan", 20), ("JPYOK", "Yokohama", 15),
    ("IDTPP", "Jakarta (Tanjung Priok)", 15), ("THLCH", "Laem Chabang", 15),
    ("VNCLI", "Ho Chi Minh City (Cat Lai)", 15), ("LKCMB", "Colombo", 15),
    ("INBOM", "Mumbai", 20), ("BDCGP", "Chattogram", 15),
    ("PKBQM", "Karachi (Port Qasim)", 15),
    # Middle East
    ("AEQWE", "Jebel Ali", 15), ("AEFJR", "Fujairah", 20), ("SAJED", "Jeddah", 15),
    ("SADMM", "Dammam", 15), ("QARLF", "Ras Laffan", 15),
    # Africa
    ("EGPSE", "Port Said East", 15), ("MACAS", "Casablanca", 15), ("ZADUR", "Durban", 15),
    ("ZACPT", "Cape Town", 15), ("TZDAR", "Dar es Salaam", 15), ("DJPOD", "Djibouti", 15),
    ("CIABJ", "Abidjan", 15),
    # Europe
    ("NLRTM", "Rotterdam", 35), ("BEANR", "Antwerp", 20), ("DEHAM", "Hamburg", 15),
    ("FRLEH", "Le Havre", 15), ("GBLGP", "London Gateway", 15), ("ITGIT", "Gioia Tauro", 15),
    ("GRPIR", "Piraeus", 15), ("TRAMR", "Istanbul (Ambarli)", 15), ("PLNOW", "Gdansk", 15),
    ("RUNVS", "Novorossiysk", 15),
    # Americas
    ("USLGB", "Los Angeles / Long Beach", 20), ("USNYC", "New York / New Jersey", 20),
    ("USHOU", "Houston", 40), ("USBAL", "Baltimore", 15), ("CAWVR", "Vancouver", 15),
    ("MXZLO", "Manzanillo", 15), ("PACTB", "Colón (Cristóbal)", 15),
    ("COSPC", "Cartagena", 15), ("BRSSZ", "Santos", 15), ("BRRIG", "Rio Grande", 15),
    ("CLSAI", "San Antonio", 15), ("PECLL", "Callao", 15),
    # Oceania
    ("AUMEL", "Melbourne", 15), ("AUSYD", "Sydney", 20), ("AUBNE", "Brisbane", 25),
    ("NZAKL", "Auckland", 15),
]  # fmt: skip

EARTH_RADIUS_KM = 6371.0088


def parse_locode_coords(s: str) -> tuple[float, float]:
    """'5154N 00117E' -> (lon, lat) in degrees."""
    lat_s, lon_s = s.split()
    lat = int(lat_s[:-3]) + int(lat_s[-3:-1]) / 60
    lon = int(lon_s[:-3]) + int(lon_s[-3:-1]) / 60
    if lat_s[-1] == "S":
        lat = -lat
    if lon_s[-1] == "W":
        lon = -lon
    return lon, lat


def distance_km(a: dict, b: dict) -> float:
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dl = math.radians(b["lon"] - a["lon"])
    h = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(h))


def build(rows: list[dict[str, str]]) -> list[dict]:
    by_code = {r["Country"] + r["Location"]: r for r in rows}
    ports: list[dict] = []
    for code, name, radius_km in CURATED:
        r = by_code.get(code)
        if r is None:
            sys.exit(f"{code}: not in the UN/LOCODE list")
        if r["Change"] == "X":
            sys.exit(f"{code}: marked for deletion")
        if not r["Coordinates"].strip():
            sys.exit(f"{code}: no coordinates")
        lon, lat = parse_locode_coords(r["Coordinates"])
        ports.append({
            "code": code, "name": name, "locode_name": r["Name"].strip(),
            "country": r["Country"], "lon": round(lon, 4), "lat": round(lat, 4),
            "radius_km": radius_km,
        })  # fmt: skip
    for i, a in enumerate(ports):
        for b in ports[i + 1 :]:
            if distance_km(a, b) < a["radius_km"] + b["radius_km"]:
                sys.exit(f"{a['code']} and {b['code']}: circles overlap")
    return sorted(ports, key=lambda p: p["code"])


def main() -> None:
    with open(sys.argv[1], encoding="utf-8") as f:
        ports = build(list(csv.DictReader(f)))
    OUT.write_text(
        json.dumps(ports, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(f"wrote {OUT} ({len(ports)} ports)")


if __name__ == "__main__":
    main()
