import json
import struct
from pathlib import Path

import pytest

from collectors.mvt import decode_points

FIXTURES = Path(__file__).parent / "fixtures"
TILE = (FIXTURES / "openwaters_tile_5_16_10.mvt").read_bytes()
EXPECTED = json.loads((FIXTURES / "openwaters_tile_5_16_10.expected.json").read_text())


# --- a tiny protobuf encoder, just enough to hand-build tiles -----------------


def varint(n: int) -> bytes:
    if n < 0:
        n += 1 << 64
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def zigzag(n: int) -> int:
    return (n << 1) ^ (n >> 63)


def key(field: int, wire: int) -> bytes:
    return varint((field << 3) | wire)


def ld(field: int, payload: bytes) -> bytes:
    return key(field, 2) + varint(len(payload)) + payload


def vint(field: int, n: int) -> bytes:
    return key(field, 0) + varint(n)


def packed(field: int, nums: list[int]) -> bytes:
    return ld(field, b"".join(varint(n) for n in nums))


def value(v) -> bytes:
    if isinstance(v, bool):
        return vint(7, int(v))
    if isinstance(v, str):
        return ld(1, v.encode())
    if isinstance(v, tuple) and v[0] == "float":
        return key(2, 5) + struct.pack("<f", v[1])
    if isinstance(v, float):
        return key(3, 1) + struct.pack("<d", v)
    if isinstance(v, tuple) and v[0] == "sint":
        return vint(6, zigzag(v[1]))
    if isinstance(v, tuple) and v[0] == "uint":
        return vint(5, v[1])
    return vint(4, v)  # int64


def moveto(points: list[tuple[int, int]]) -> list[int]:
    cmds = [(len(points) << 3) | 1]
    cx = cy = 0
    for x, y in points:
        cmds += [zigzag(x - cx), zigzag(y - cy)]
        cx, cy = x, y
    return cmds


def feature(
    tags: list[int], geom: list[int], gtype: int = 1, fid: int | None = None
) -> bytes:
    out = b"" if fid is None else vint(1, fid)
    return out + packed(2, tags) + vint(3, gtype) + packed(4, geom)


def layer(
    name: str,
    features: list[bytes],
    keys: list[str],
    values: list,
    extent: int | None = 4096,
) -> bytes:
    out = vint(15, 2) + ld(1, name.encode())
    for f in features:
        out += ld(2, f)
    for k in keys:
        out += ld(3, k.encode())
    for v in values:
        out += ld(4, value(v))
    if extent is not None:
        out += vint(5, extent)
    return out


def tile(*layers: bytes) -> bytes:
    return b"".join(ld(3, lyr) for lyr in layers)


# --- the real fixture -----------------------------------------------------------


def test_fixture_extent_and_count():
    extent, points = decode_points(TILE, "vessels")
    assert extent == EXPECTED["extent"] == 4096
    assert len(points) == EXPECTED["count"] == 1009


def test_fixture_first_25_match_reference_decode():
    _, points = decode_points(TILE, "vessels")
    for (x, y, props), want in zip(points, EXPECTED["first"], strict=False):
        assert (x, y) == (want["x"], want["y"])
        assert props.keys() == want["properties"].keys()
        for k, v in want["properties"].items():
            if isinstance(v, float):
                assert props[k] == pytest.approx(v, rel=1e-6)
            else:
                assert props[k] == v and type(props[k]) is type(v)
    assert len(EXPECTED["first"]) == 25


# --- hand-built tiles -------------------------------------------------------------


def test_two_features_with_every_value_type():
    keys = ["s", "i", "f", "d", "b", "neg", "u"]
    values = [
        "hello",
        42,
        ("float", 1.5),
        2.25,
        True,
        ("sint", -7),
        ("uint", 9),
        False,
        -3,
    ]
    f1 = feature([0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6], moveto([(10, 20)]), fid=1)
    f2 = feature([4, 7, 1, 8], moveto([(4095, 0)]), fid=2)
    extent, points = decode_points(
        tile(layer("vessels", [f1, f2], keys, values)), "vessels"
    )
    assert extent == 4096
    assert points == [
        (
            10,
            20,
            {"s": "hello", "i": 42, "f": 1.5, "d": 2.25, "b": True, "neg": -7, "u": 9},
        ),
        (4095, 0, {"b": False, "i": -3}),
    ]


def test_multipoint_feature_yields_each_point():
    f = feature([0, 0], moveto([(5, 5), (100, 50)]))
    _, points = decode_points(tile(layer("vessels", [f], ["k"], ["v"])), "vessels")
    assert points == [(5, 5, {"k": "v"}), (100, 50, {"k": "v"})]


def test_non_point_features_are_skipped():
    line = feature([], [9, 0, 0, 10, 2, 2], gtype=2)  # LineString
    pt = feature([], moveto([(1, 2)]))
    _, points = decode_points(tile(layer("vessels", [line, pt], [], [])), "vessels")
    assert points == [(1, 2, {})]


def test_layer_selected_by_name_and_extent_read():
    other = layer("other", [feature([], moveto([(1, 1)]))], [], [])
    mine = layer("vessels", [feature([], moveto([(3, 4)]))], [], [], extent=512)
    assert decode_points(tile(other, mine), "vessels") == (512, [(3, 4, {})])


def test_extent_defaults_to_4096():
    lyr = layer("vessels", [feature([], moveto([(3, 4)]))], [], [], extent=None)
    assert decode_points(tile(lyr), "vessels") == (4096, [(3, 4, {})])


def test_unknown_layer_gives_no_points():
    assert (
        decode_points(
            tile(layer("other", [feature([], moveto([(1, 1)]))], [], [])), "vessels"
        )[1]
        == []
    )
    assert decode_points(TILE, "nope")[1] == []
    assert decode_points(b"", "vessels")[1] == []


def test_unknown_fields_are_skipped():
    extra = (
        key(9, 5)
        + b"\x00\x00\x00\x00"
        + key(10, 1)
        + b"\x00" * 8
        + vint(11, 3)
        + ld(12, b"zz")
    )
    lyr = layer("vessels", [feature([], moveto([(3, 4)]))], [], []) + extra
    assert decode_points(tile(lyr) + extra, "vessels") == (4096, [(3, 4, {})])


@pytest.mark.parametrize("cut", [1, 5, 50, len(TILE) // 2, len(TILE) - 1])
def test_truncated_bytes_raise_value_error(cut):
    with pytest.raises(ValueError):
        decode_points(TILE[:cut], "vessels")


def test_bad_tag_index_raises_value_error():
    f = feature([0, 5], moveto([(1, 1)]))  # value index 5 does not exist
    with pytest.raises(ValueError):
        decode_points(tile(layer("vessels", [f], ["k"], ["v"])), "vessels")


def test_zero_extent_raises_value_error():
    lyr = layer("vessels", [feature([], moveto([(3, 4)]))], [], [], extent=0)
    with pytest.raises(ValueError):
        decode_points(tile(lyr), "vessels")
