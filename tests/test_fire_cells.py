import pytest

from api.fire_cells import FireCells, cell_id

T = 1_797_000_000.0


def test_cell_id_is_a_tenth_of_a_degree():
    assert cell_id(19.40108, -155.28175) == "194:-1553"
    assert cell_id(-0.04, 0.04) == "0:0"
    assert cell_id(-12.36, 130.55) == "-124:1306"
    assert cell_id(89.99, 179.99) == "900:1800"


def test_add_aggregates_into_one_cell():
    c = FireCells()
    assert c.add("a", T, 10.01, 20.01, 5.0) == "200:100"
    assert c.add("b", T + 60, 10.03, 20.03, 12.5) == "200:100"
    assert c.add("c", T - 600, 10.02, 20.02, None) == "200:100"
    row = c.row("200:100")
    # id, lon, lat (running mean), max frp, n, newest t, oldest t0
    assert row[0] == "200:100"
    assert row[1] == pytest.approx(10.02) and row[2] == pytest.approx(20.02)
    assert row[3:] == [12.5, 3, T + 60, T - 600]
    assert len(c) == 1


def test_duplicate_detection_counts_once():
    c = FireCells()
    c.add("a", T, 10.01, 20.01, 5.0)
    assert c.add("a", T, 10.01, 20.01, 5.0) is None
    assert c.row("200:100")[4] == 1


def test_separate_cells():
    c = FireCells()
    c.add("a", T, 10.01, 20.01, 5.0)
    c.add("b", T, 10.21, 20.01, 5.0)
    assert sorted(c.ids()) == ["200:100", "200:102"]


def test_prune_drops_old_detections_and_recomputes():
    c = FireCells()
    c.add("old", T - 7200, 10.04, 20.04, 90.0)
    c.add("new", T, 10.00, 20.00, 3.0)
    c.add("lone", T - 7200, 50.0, 50.0, 1.0)
    changed, emptied = c.prune(cutoff=T - 3600)
    assert changed == ["200:100"] and emptied == ["500:500"]
    row = c.row("200:100")
    assert row[1:] == [10.0, 20.0, 3.0, 1, T, T]
    assert c.ids() == ["200:100"]
    # nothing left to prune: no work, no changes
    assert c.prune(cutoff=T - 3600) == ([], [])
    # a pruned key may come back (it is no longer remembered)
    assert c.add("old", T - 7200, 10.04, 20.04, 90.0) == "200:100"


def test_prune_everything():
    c = FireCells()
    c.add("a", T, 1.0, 1.0, 1.0)
    assert c.prune(cutoff=T + 1) == ([], ["10:10"])
    assert len(c) == 0
    with pytest.raises(KeyError):
        c.row("10:10")


def test_max_frp_all_unknown():
    c = FireCells()
    c.add("a", T, 1.0, 1.0, None)
    assert c.row("10:10")[3] is None
