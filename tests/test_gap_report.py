"""gap_report.find_gaps is pure; these need no database."""

from datetime import UTC, datetime, timedelta

from scripts.gap_report import Fetch, exit_code, find_gaps

T0 = datetime(2026, 12, 20, tzinfo=UTC)


def f(minutes: float, ok: bool = True, cause: str = "ok") -> Fetch:
    return Fetch(T0 + timedelta(minutes=minutes), ok, cause if not ok else "ok")


def gaps(fetches, until_min):
    return find_gaps("s", fetches, T0, T0 + timedelta(minutes=until_min))


def test_dense_fetches_have_no_gaps():
    assert gaps([f(m) for m in range(0, 31, 5)], 30) == []


def test_exactly_ten_minutes_is_not_a_gap():
    assert gaps([f(0), f(10)], 10) == []


def test_upstream_only_failures_label_upstream():
    [g] = gaps([f(0), f(4, False, "upstream"), f(8, False, "upstream"), f(11)], 11)
    assert (g.label, g.upstream_failures, g.internal_failures) == ("upstream", 2, 0)
    assert exit_code([g]) == 0


def test_no_records_is_internal():
    [g] = gaps([f(0), f(12)], 12)
    assert g.label == "internal" and exit_code([g]) == 1


def test_any_internal_failure_is_internal():
    [g] = gaps([f(0), f(5, False, "internal"), f(12)], 12)
    assert g.label == "internal"


def test_both_kinds_is_mixed():
    [g] = gaps([f(0), f(4, False, "upstream"), f(8, False, "internal"), f(12)], 12)
    assert g.label == "mixed" and exit_code([g]) == 1


def test_leading_and_trailing_stretches_count():
    gs = gaps([f(15), f(16)], 40)
    assert [(g.start, g.end) for g in gs] == [
        (T0, T0 + timedelta(minutes=15)),
        (T0 + timedelta(minutes=16), T0 + timedelta(minutes=40)),
    ]


def test_no_fetches_at_all_is_one_internal_gap():
    [g] = gaps([], 30)
    assert g.label == "internal"


def test_failures_outside_window_ignored():
    [g] = gaps([f(-5, False, "internal"), f(0), f(12)], 12)
    assert (
        g.label == "internal" and g.internal_failures == 0
    )  # silent, not blamed on an out-of-window failure


def test_failure_at_window_edges_is_counted():
    [g] = gaps([f(0, False, "internal"), f(15, False, "upstream")], 15)
    assert (g.upstream_failures, g.internal_failures) == (1, 1) and g.label == "mixed"


def test_failure_sharing_success_instant_is_not_double_counted():
    gs = gaps([f(0), f(12, False, "internal"), f(12), f(25)], 25)
    assert [g.internal_failures for g in gs] == [0, 0]
