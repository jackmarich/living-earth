import pytest

from shared.ais import ship_category


@pytest.mark.parametrize(
    ("code", "cat"),
    [
        (70, "cargo"), (79, "cargo"), (80, "tanker"), (89, "tanker"),
        (60, "passenger"), (69, "passenger"), (30, "fishing"),
        (31, "tug"), (32, "tug"), (52, "tug"), (36, "pleasure"), (37, "pleasure"),
        (40, "highspeed"), (49, "highspeed"), (0, "other"), (99, "other"),
        (90, "other"), (59, "other"), (None, "other"),
    ],
)  # fmt: skip
def test_ship_category(code, cat):
    assert ship_category(code) == cat
