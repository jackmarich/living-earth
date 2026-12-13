from __future__ import annotations

import gzip
import json
import math
import random
from datetime import UTC, datetime, timedelta

from api.live_state import FIELDS, LiveState
from shared.events import Event

T = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def plane(eid="abc123", t=T, lon=10.0, lat=50.0, **kw) -> Event:
    return Event(
        source="adsbfi", kind="aircraft", entity_id=eid, observed_at=t, received_at=t,
        lon=lon, lat=lat, alt_m=kw.pop("alt_m", 10000.0), speed_ms=kw.pop("speed_ms", 200.0),
        heading_deg=kw.pop("heading_deg", 90.0), attrs=kw.pop("attrs", {"callsign": "TST1"}),
    )  # fmt: skip


def quake(mag=4.1, eid="us1", t=T, updated=None) -> Event:
    attrs = {
        "mag": mag,
        "place": "Somewhere",
        "depth_km": 8.0,
        "url": "u",
        "magType": "ml",
    }
    if updated:
        attrs["updated"] = updated.isoformat()
    return Event(
        source="usgs", kind="earthquake", entity_id=eid, observed_at=t, received_at=t,
        lon=-120.5, lat=35.25, attrs=attrs,
    )  # fmt: skip


def rows(snap, kind):
    return snap["layers"][kind]["rows"]


def test_fields_order():
    assert FIELDS["aircraft"][:3] == ["id", "lon", "lat"]
    assert FIELDS["earthquake"][-1] == "place"


def test_apply_newer_replaces_older():
    s = LiveState()
    s.apply(plane(t=T, lon=1.0))
    s.apply(plane(t=T + timedelta(seconds=10), lon=2.0))
    r = rows(s.snapshot({"aircraft"}), "aircraft")
    assert len(r) == 1 and r[0][1] == 2.0


def test_apply_older_ignored():
    s = LiveState()
    s.apply(plane(t=T + timedelta(seconds=10), lon=2.0))
    s.drain_changes()
    s.apply(plane(t=T, lon=1.0))
    assert rows(s.snapshot({"aircraft"}), "aircraft")[0][1] == 2.0
    assert s.drain_changes()["layers"] == {}


def test_snapshot_row_shape():
    s = LiveState()
    s.apply(plane(attrs={"callsign": "TST1", "on_ground": True}))
    snap = s.snapshot({"aircraft"})
    assert snap["t"] == "snapshot"
    assert snap["layers"]["aircraft"]["fields"] == FIELDS["aircraft"]
    assert rows(snap, "aircraft")[0] == [
        "abc123", 10.0, 50.0, 10000.0, 200.0, 90.0, T.timestamp(), "TST1", True,
    ]  # fmt: skip


def test_expire_aircraft_after_900s():
    s = LiveState()
    s.apply(plane())
    s.drain_changes()
    s.expire(T + timedelta(seconds=900))
    assert s.counts()["aircraft"] == 1
    s.expire(T + timedelta(seconds=901))
    assert s.counts()["aircraft"] == 0
    d = s.drain_changes()
    assert d["layers"]["aircraft"]["remove"] == ["abc123"]
    assert d["layers"]["aircraft"]["upsert"] == []


def test_expire_earthquake_after_24h():
    s = LiveState()
    s.apply(quake())
    s.expire(T + timedelta(hours=24, seconds=1))
    assert s.counts()["earthquake"] == 0


def test_earthquake_revision_updates_not_duplicates():
    s = LiveState()
    s.apply(quake(4.1, updated=T))
    s.drain_changes()
    s.apply(quake(4.6, updated=T + timedelta(minutes=5)))
    r = rows(s.snapshot({"earthquake"}), "earthquake")
    assert len(r) == 1 and r[0][3] == 4.6
    d = s.drain_changes()
    assert [x[0] for x in d["layers"]["earthquake"]["upsert"]] == ["us1"]
    assert d["layers"]["earthquake"]["upsert"][0][3] == 4.6


def test_earthquake_revision_with_same_observed_at_and_no_updated():
    s = LiveState()
    s.apply(quake(4.1))
    s.apply(quake(4.6))
    assert rows(s.snapshot({"earthquake"}), "earthquake")[0][3] == 4.6


def test_earthquake_stale_revision_ignored():
    s = LiveState()
    s.apply(quake(4.6, updated=T + timedelta(minutes=5)))
    s.apply(quake(4.1, updated=T))
    assert rows(s.snapshot({"earthquake"}), "earthquake")[0][3] == 4.6


def test_snapshot_filtered_by_kinds():
    s = LiveState()
    s.apply(plane())
    s.apply(quake())
    snap = s.snapshot({"earthquake"})
    assert "aircraft" not in snap["layers"] and "earthquake" in snap["layers"]
    assert s.snapshot(set())["layers"] == {}


def test_delta_upsert_then_remove_then_upsert_again():
    s = LiveState()
    s.apply(plane())
    s.expire(T + timedelta(hours=1))  # upsert cancelled by remove
    d = s.drain_changes()["layers"]["aircraft"]
    assert d["upsert"] == [] and d["remove"] == ["abc123"]
    s.apply(plane(t=T + timedelta(hours=1)))  # comes back
    d = s.drain_changes()["layers"]["aircraft"]
    assert len(d["upsert"]) == 1 and d["remove"] == []


def test_drain_clears_changes():
    s = LiveState()
    s.apply(plane())
    assert s.drain_changes()["layers"]["aircraft"]["upsert"]
    assert s.drain_changes()["layers"] == {}


def test_non_finite_and_bad_positions_dropped_from_wire():
    s = LiveState()
    s.apply(plane("nan1", lon=math.nan))
    s.apply(plane("inf1", lat=math.inf))
    s.apply(plane("range1", lat=95.0))
    s.apply(plane("ok1", alt_m=math.nan, speed_ms=math.inf, heading_deg=-math.inf))
    r = rows(s.snapshot({"aircraft"}), "aircraft")
    assert [x[0] for x in r] == ["ok1"]
    assert r[0][3:6] == [None, None, None]
    json.dumps(s.snapshot({"aircraft"}), allow_nan=False)


def test_unknown_kind_ignored():
    s = LiveState()
    e = plane()
    s.apply(Event(**{**e.__dict__, "kind": "tsunami"}))
    assert s.counts() == {
        "aircraft": 0, "earthquake": 0, "vessel": 0, "fire": 0, "storm": 0,
    }  # fmt: skip


def test_snapshot_size_10k():
    """Measured: 287 KB gzipped, 755 KB raw for 10k synthetic aircraft (limit 1 MB)."""
    rnd = random.Random(1)
    s = LiveState()
    for i in range(10_000):
        s.apply(
            plane(
                f"{rnd.getrandbits(24):06x}", t=T + timedelta(seconds=rnd.random() * 600),
                lon=rnd.uniform(-180, 180), lat=rnd.uniform(-85, 85),
                alt_m=rnd.uniform(0, 13000), speed_ms=rnd.uniform(0, 300),
                heading_deg=rnd.uniform(0, 360), attrs={"callsign": f"AB{i:05d}"},
            )
        )  # fmt: skip
    raw = json.dumps(s.snapshot({"aircraft"}), separators=(",", ":")).encode()
    assert len(gzip.compress(raw)) < 1_000_000
    assert len(raw) < 1_000_000


def ship(eid="123456789", t=T, **kw) -> Event:
    return Event(
        source="openwaters", kind="vessel", entity_id=eid, observed_at=t, received_at=t,
        lon=kw.pop("lon", 4.5), lat=kw.pop("lat", 51.9), speed_ms=kw.pop("speed_ms", 6.0),
        heading_deg=kw.pop("heading_deg", 270.0),
        attrs=kw.pop("attrs", {"name": " MAERSK X ", "type": 71, "flag": "DK"}),
    )  # fmt: skip


def test_vessel_fields_and_row():
    assert FIELDS["vessel"] == [
        "id", "lon", "lat", "speed_ms", "heading_deg", "t", "name", "cat", "flag",
    ]  # fmt: skip
    s = LiveState()
    s.apply(ship())
    row = rows(s.snapshot({"vessel"}), "vessel")[0]
    assert row == [
        "123456789",
        4.5,
        51.9,
        6.0,
        270.0,
        T.timestamp(),
        "MAERSK X",
        "cargo",
        "DK",
    ]
    assert s.get("vessel", "123456789")["cat"] == "cargo"


def test_vessel_missing_attrs_and_snapshot_filter():
    s = LiveState()
    s.apply(ship(attrs={}))
    assert rows(s.snapshot({"vessel"}), "vessel")[0][6:] == [None, "other", None]
    assert "vessel" not in s.snapshot({"aircraft"})["layers"]
    assert s.counts()["vessel"] == 1


def test_vessel_expires_after_1800s():
    s = LiveState()
    s.apply(ship())
    s.drain_changes()
    s.expire(T + timedelta(seconds=1800))
    assert s.counts()["vessel"] == 1
    s.expire(T + timedelta(seconds=1801))
    assert s.counts()["vessel"] == 0
    assert s.drain_changes()["layers"]["vessel"]["remove"] == ["123456789"]


def fire(key="N21|a", t=T, lon=10.01, lat=20.01, frp=5.0) -> Event:
    return Event(
        source="firms", kind="fire", entity_id=key, observed_at=t, received_at=t,
        lon=lon, lat=lat,
        attrs={"frp": frp, "bright_ti4": 330.0, "confidence": "nominal", "satellite": "N21",
               "daynight": "N"},
    )  # fmt: skip


def test_fire_fields_and_cell_aggregation():
    assert FIELDS["fire"] == ["id", "lon", "lat", "frp", "n", "t", "t0"]
    s = LiveState(clock=lambda: T.timestamp())
    s.apply(fire("a", lon=10.01, lat=20.01, frp=5.0))
    s.apply(fire("b", t=T + timedelta(minutes=1), lon=10.03, lat=20.03, frp=40.0))
    s.apply(fire("a", lon=10.01, lat=20.01, frp=5.0))  # same detection again
    s.apply(fire("c", lon=-60.0, lat=-10.0, frp="x"))  # bad frp: unknown
    snap = rows(s.snapshot({"fire"}), "fire")
    cells = {r[0]: r for r in snap}
    assert set(cells) == {"200:100", "-100:-600"}
    assert cells["200:100"][1:] == [
        10.02,
        20.02,
        40.0,
        2,
        T.timestamp() + 60,
        T.timestamp(),
    ]
    assert cells["-100:-600"][3] is None
    assert s.counts()["fire"] == 2
    assert s.get("fire", "200:100")["n"] == 2
    delta = s.drain_changes()["layers"]["fire"]
    assert sorted(r[0] for r in delta["upsert"]) == ["-100:-600", "200:100"]


def test_fire_cell_expires_24h_after_newest_detection():
    s = LiveState(clock=lambda: T.timestamp())
    s.apply(fire("a", t=T))
    s.apply(fire("b", t=T + timedelta(hours=2), frp=1.0))
    s.apply(fire("c", t=T, lon=50.0, lat=50.0))
    s.drain_changes()
    s.expire(T + timedelta(hours=24))
    assert s.counts()["fire"] == 2 and s.drain_changes()["layers"] == {}
    s.expire(T + timedelta(hours=24, seconds=1))
    # the older detection leaves its cell; the lone cell goes
    delta = s.drain_changes()["layers"]["fire"]
    assert delta["remove"] == ["500:500"]
    assert [r[0] for r in delta["upsert"]] == ["200:100"] and delta["upsert"][0][4] == 1
    s.expire(T + timedelta(hours=26, seconds=1))
    assert s.counts()["fire"] == 0
    assert s.drain_changes()["layers"]["fire"]["remove"] == ["200:100"]


def test_fire_cell_comes_back_after_removal():
    s = LiveState(clock=lambda: T.timestamp())
    s.apply(fire("a", t=T))
    s.expire(T + timedelta(hours=25))
    s.drain_changes()
    s.apply(fire("b", t=T + timedelta(hours=25)))
    delta = s.drain_changes()["layers"]["fire"]
    assert delta["remove"] == [] and [r[0] for r in delta["upsert"]] == ["200:100"]


def test_fire_older_than_24h_is_skipped_at_apply():
    s = LiveState(clock=lambda: (T + timedelta(hours=24, seconds=1)).timestamp())
    s.apply(fire("stale", t=T))
    assert s.counts()["fire"] == 0 and s.drain_changes()["layers"] == {}
    s.apply(fire("fresh", t=T + timedelta(seconds=2)))
    assert s.counts()["fire"] == 1


def test_fire_snapshot_size_30k_cells():
    """About 30k cells a day were measured on 2026-12-13; budget 2.5 MB raw."""
    from api.ws import _dumps

    rnd = random.Random(2)
    s = LiveState(clock=lambda: T.timestamp())
    seen = 0
    while s.counts()["fire"] < 30_000:
        seen += 1
        s.apply(
            fire(
                f"N21|{seen}", t=T - timedelta(seconds=rnd.random() * 86000),
                lon=rnd.uniform(-180, 180), lat=rnd.uniform(-60, 70), frp=rnd.uniform(0.5, 900),
            )
        )  # fmt: skip
    raw = _dumps(s.snapshot({"fire"})).encode()
    assert len(raw) < 2_500_000


# --- storms ------------------------------------------------------------------------


def storm(
    eid="1001338", t=T, updated=None, ended=False, lon=127.4, lat=31.2, wind=296.3
):
    attrs = {
        "name": "CHAMPI-26", "alert": "Red", "wind_kmh": wind, "category": "Typhoon",
        "countries": ["Japan"], "url": "https://www.gdacs.org/report", "episode": 46,
        "updated": (updated or t).isoformat(), "past": [[lon, lat, t.timestamp(), None]],
        "forecast": [[lon + 1, lat + 1, t.timestamp() + 21600, None]],
        "cone": [[lon, lat], [lon + 1, lat], [lon, lat + 1], [lon, lat]],
    }  # fmt: skip
    if ended:
        attrs["ended"] = True
    return Event(
        source="gdacs", kind="storm", entity_id=eid, observed_at=t, received_at=t,
        lon=lon, lat=lat, attrs=attrs,
    )  # fmt: skip


def test_storm_fields_row_and_data():
    assert FIELDS["storm"] == ["id", "lon", "lat", "wind_kmh", "t", "name", "alert"]
    s = LiveState()
    s.apply(storm())
    assert rows(s.snapshot({"storm"}), "storm") == [
        ["1001338", 127.4, 31.2, 296.3, T.timestamp(), "CHAMPI-26", "Red"]
    ]
    d = s.storm("1001338")
    assert d["id"] == "1001338" and d["lon"] == 127.4 and d["t"] == T.timestamp()
    assert d["name"] == "CHAMPI-26" and d["cone"][0] == [127.4, 31.2]
    assert len(d["past"]) == 1 and len(d["forecast"]) == 1
    assert s.storms() == [d]
    assert s.storm("nope") is None


def test_storm_expires_9h_after_its_last_gdacs_update():
    s = LiveState()
    # advisory 18:00, published by GDACS at 22:00: counts from the update
    s.apply(storm(t=T, updated=T + timedelta(hours=4)))
    s.expire(T + timedelta(hours=4 + 8, minutes=59))
    assert s.counts()["storm"] == 1
    s.drain_changes()
    s.expire(T + timedelta(hours=4 + 9, seconds=1))
    assert s.counts()["storm"] == 0 and s.storms() == []
    assert s.drain_changes()["layers"]["storm"]["remove"] == ["1001338"]


def test_storm_newer_update_replaces_older_is_ignored():
    s = LiveState()
    s.apply(storm(t=T, wind=100.0))
    s.apply(storm(t=T + timedelta(hours=6), wind=150.0))
    s.apply(storm(t=T, wind=50.0))  # late re-delivery of the old advisory
    assert s.get("storm", "1001338")["wind_kmh"] == 150.0
    assert s.storm("1001338")["wind_kmh"] == 150.0


def test_ended_storm_is_removed_at_once_and_not_revived_by_older_events():
    s = LiveState()
    s.apply(storm(t=T))
    s.drain_changes()
    s.apply(storm(t=T, updated=T + timedelta(hours=1), ended=True))
    assert s.counts()["storm"] == 0 and s.storms() == []
    delta = s.drain_changes()["layers"]["storm"]
    assert delta == {"upsert": [], "remove": ["1001338"]}
    s.apply(storm(t=T))  # stale copy of the last advisory
    assert s.counts()["storm"] == 0
    s.apply(storm(t=T + timedelta(hours=30)))  # a genuinely newer revision
    assert s.counts()["storm"] == 1


def test_ended_storm_never_seen_is_harmless():
    s = LiveState()
    s.apply(storm(ended=True))
    assert s.counts()["storm"] == 0
    assert s.drain_changes()["layers"] == {}


def test_record_at_the_ended_markers_update_revives_the_storm():
    s = LiveState()
    d = T + timedelta(hours=4)
    s.apply(storm(t=T, updated=d))
    s.apply(storm(t=T, updated=d, ended=True))  # stamped with the last update D
    assert s.counts()["storm"] == 0
    s.apply(storm(t=T, updated=d))  # current again, same datemodified
    assert s.counts()["storm"] == 1 and s.storm("1001338") is not None
