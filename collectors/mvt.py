"""A minimal Mapbox Vector Tile decoder: Point features of one layer.

Hand-written to avoid a protobuf dependency. Spec: https://github.com/mapbox/vector-tile-spec (v2).
Tile.layers = 3; Layer: name = 1, features = 2, keys = 3, values = 4, extent = 5, version = 15;
Feature: id = 1, tags = 2 (packed), type = 3, geometry = 4 (packed); Value: string = 1,
float = 2, double = 3, int64 = 4, uint64 = 5, sint64 = 6, bool = 7.
Malformed or truncated input raises ValueError.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from typing import Any

DEFAULT_EXTENT = 4096
_POINT = 1
_MOVE_TO = 1


def _varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(buf):
            raise ValueError("truncated varint")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7
        if shift >= 70:
            raise ValueError("varint too long")


def _zigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def _fields(buf: bytes) -> Iterator[tuple[int, int, Any]]:
    """Yield (field number, wire type, value): int for varints, bytes otherwise."""
    pos, end = 0, len(buf)
    while pos < end:
        tag, pos = _varint(buf, pos)
        field, wire = tag >> 3, tag & 7
        if wire == 0:
            val, pos = _varint(buf, pos)
        elif wire == 2:
            n, pos = _varint(buf, pos)
            if pos + n > end:
                raise ValueError("truncated length-delimited field")
            val, pos = buf[pos : pos + n], pos + n
        elif wire in (1, 5):
            n = 8 if wire == 1 else 4
            if pos + n > end:
                raise ValueError("truncated fixed-width field")
            val, pos = buf[pos : pos + n], pos + n
        else:
            raise ValueError(f"unsupported wire type {wire}")
        yield field, wire, val


def _packed(wire: int, val: Any) -> list[int]:
    """A repeated uint32 field: packed (wire 2) or a single unpacked varint."""
    if wire == 0:
        return [val]
    if wire != 2:
        raise ValueError("bad wire type for packed field")
    out: list[int] = []
    pos = 0
    while pos < len(val):
        n, pos = _varint(val, pos)
        out.append(n)
    return out


def _value(buf: bytes) -> Any:
    v: Any = None
    for field, wire, val in _fields(buf):
        if field == 1 and wire == 2:
            v = val.decode("utf-8", errors="replace")
        elif field == 2 and wire == 5:
            v = struct.unpack("<f", val)[0]
        elif field == 3 and wire == 1:
            v = struct.unpack("<d", val)[0]
        elif field == 4 and wire == 0:
            v = val - (1 << 64) if val >= 1 << 63 else val
        elif field == 5 and wire == 0:
            v = val
        elif field == 6 and wire == 0:
            v = _zigzag(val)
        elif field == 7 and wire == 0:
            v = bool(val)
    return v


def _points(geometry: list[int]) -> list[tuple[int, int]]:
    """MoveTo commands only (a Point or MultiPoint); cursor is cumulative."""
    out: list[tuple[int, int]] = []
    x = y = i = 0
    while i < len(geometry):
        cmd = geometry[i]
        cid, count = cmd & 7, cmd >> 3
        i += 1
        if cid != _MOVE_TO:
            raise ValueError(f"unexpected command {cid} in point geometry")
        if i + 2 * count > len(geometry):
            raise ValueError("truncated geometry")
        for _ in range(count):
            x += _zigzag(geometry[i])
            y += _zigzag(geometry[i + 1])
            i += 2
            out.append((x, y))
    return out


def _decode_layer(
    buf: bytes,
) -> tuple[str | None, int, list[str], list[Any], list[bytes]]:
    name: str | None = None
    extent = DEFAULT_EXTENT
    keys: list[str] = []
    values: list[Any] = []
    raw_features: list[bytes] = []
    for field, wire, val in _fields(buf):
        if field == 1 and wire == 2:
            name = val.decode("utf-8", errors="replace")
        elif field == 2 and wire == 2:
            raw_features.append(val)
        elif field == 3 and wire == 2:
            keys.append(val.decode("utf-8", errors="replace"))
        elif field == 4 and wire == 2:
            values.append(_value(val))
        elif field == 5 and wire == 0:
            extent = val
    return name, extent, keys, values, raw_features


def _decode_feature(
    raw: bytes, keys: list[str], values: list[Any]
) -> list[tuple[int, int, dict[str, Any]]]:
    tags: list[int] = []
    geometry: list[int] = []
    gtype = 0
    for field, wire, val in _fields(raw):
        if field == 2:
            tags.extend(_packed(wire, val))
        elif field == 3 and wire == 0:
            gtype = val
        elif field == 4:
            geometry.extend(_packed(wire, val))
    if gtype != _POINT:
        return []
    if len(tags) % 2:
        raise ValueError("odd number of feature tags")
    props: dict[str, Any] = {}
    for k, v in zip(tags[::2], tags[1::2], strict=True):
        if k >= len(keys) or v >= len(values):
            raise ValueError("feature tag index out of range")
        props[keys[k]] = values[v]
    pts = _points(geometry)
    return [(x, y, props if len(pts) == 1 else dict(props)) for x, y in pts]


def decode_points(
    data: bytes, layer: str
) -> tuple[int, list[tuple[int, int, dict[str, Any]]]]:
    """(extent, [(x, y, properties)]) for the Point features of `layer`, in tile
    coordinates (y grows downward; points in the tile buffer may lie outside
    0..extent). A missing layer gives (4096, [])."""
    for field, wire, val in list(_fields(data)):  # list(): a truncated tile fails whole
        if field != 3 or wire != 2:
            continue
        name, extent, keys, values, raw_features = _decode_layer(val)
        if name != layer:
            continue
        if extent <= 0:
            raise ValueError("layer extent must be positive")
        points: list[tuple[int, int, dict[str, Any]]] = []
        for raw in raw_features:
            points.extend(_decode_feature(raw, keys, values))
        return extent, points
    return DEFAULT_EXTENT, []
