import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "make_major_ports", ROOT / "scripts" / "make_major_ports.py"
)
mp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mp)

LISTED_RADII = {
    "CNSHG": 20, "CNNBG": 20, "CNQIN": 20, "KRPUS": 20, "CNTXG": 20, "SGSIN": 25, "INBOM": 20,
    "AEFJR": 20, "NLRTM": 35, "BEANR": 20, "USLGB": 20, "USNYC": 20, "USHOU": 40,
    "AUSYD": 20, "AUBNE": 25,
}  # fmt: skip


def test_parse_coords():
    lon, lat = mp.parse_locode_coords("5154N 00117E")
    assert lon == pytest.approx(1.2833, abs=1e-3)
    assert lat == pytest.approx(51.9)
    assert mp.parse_locode_coords("2951S 03101E")[1] < 0
    assert mp.parse_locode_coords("3346N 11811W")[0] < 0


def row(code, coords="5154N 00117E", change=""):
    return {
        "Change": change, "Country": code[:2], "Location": code[2:], "Name": code,
        "Coordinates": coords,
    }  # fmt: skip


def test_build_ok(monkeypatch):
    monkeypatch.setattr(mp, "CURATED", [("AAAAA", "A", 15), ("BBBBB", "B", 15)])
    out = mp.build([row("AAAAA"), row("BBBBB", "0000N 09000E")])
    assert [p["code"] for p in out] == ["AAAAA", "BBBBB"]
    assert set(out[0]) == {
        "code",
        "name",
        "locode_name",
        "country",
        "lon",
        "lat",
        "radius_km",
    }


@pytest.mark.parametrize(
    "rows",
    [
        [row("AAAAA")],  # BBBBB missing
        [row("AAAAA"), row("BBBBB", coords="")],
        [row("AAAAA"), row("BBBBB", change="X")],
        [row("AAAAA"), row("BBBBB", "5154N 00130E")],  # ~11 km apart, circles overlap
    ],
)
def test_build_rejects(monkeypatch, rows):
    monkeypatch.setattr(mp, "CURATED", [("AAAAA", "A", 15), ("BBBBB", "B", 15)])
    with pytest.raises(SystemExit):
        mp.build(rows)


def test_committed_json():
    ports = json.loads(
        (ROOT / "shared" / "major_ports.json").read_text(encoding="utf-8")
    )
    assert len(ports) == 55
    codes = [p["code"] for p in ports]
    assert len(set(codes)) == 55 and codes == sorted(codes)
    for p in ports:
        assert p["radius_km"] == LISTED_RADII.get(p["code"], 15), p["code"]
        assert -180 <= p["lon"] <= 180 and -90 <= p["lat"] <= 90
    assert sum(p["lon"] < -30 for p in ports) >= 3
    assert sum(p["lat"] < -10 for p in ports) >= 3
