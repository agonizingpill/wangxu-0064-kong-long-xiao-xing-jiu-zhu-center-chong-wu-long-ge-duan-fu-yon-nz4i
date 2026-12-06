"""Unit tests for the pure clip-loosening scheduling policy (no database needed)."""
from datetime import date, timedelta

import pytest

from domain import clip_decision as cd


def patrol(tag, points):
    """points: list of (seq, day, loose) tuples for one tag."""
    return [{"tag": tag, "seq": seq, "day": day, "loose": loose} for seq, day, loose in points]


def test_first_loose_day_uses_sequence_and_none_when_always_tight():
    assert cd.first_loose_day(patrol("t", [(1, 3, False), (2, 5, True), (3, 7, True)])) == 5
    assert cd.first_loose_day(patrol("t", [(1, 7, False), (2, 14, False)])) is None


def test_last_tight_to_first_loose_counts_as_one_interval():
    # Tight at day 3 then loose at day 5: a single loosening interval, counted once.
    records = patrol("a", [(1, 3, False), (2, 5, True)])
    loosened, total = cd.loosened_within(records)
    assert (loosened, total) == (1, 1)


def test_always_tight_enters_denominator_but_not_loose_count():
    records = patrol("a", [(1, 7, False), (2, 14, False)]) + patrol("b", [(1, 3, True)])
    loosened, total = cd.loosened_within(records)
    assert total == 2
    assert loosened == 1


def test_first_loose_after_window_is_not_early_loose():
    records = patrol("a", [(1, 7, False), (2, 10, True)])
    loosened, total = cd.loosened_within(records)
    assert (loosened, total) == (0, 1)


def test_loose_exactly_on_day_seven_is_within_early_window():
    records = patrol("a", [(1, 7, True)])
    loosened, _ = cd.loosened_within(records)
    assert loosened == 1


def test_grouping_is_by_tag_even_with_interleaved_readings():
    records = (
        patrol("a", [(2, 5, True)])
        + patrol("b", [(1, 3, False)])
        + patrol("a", [(1, 3, False)])
        + patrol("b", [(2, 7, True)])
    )
    loosened, total = cd.loosened_within(records)
    assert total == 2
    assert loosened == 2


def test_wilson_bounds_within_unit_interval_and_centers_on_proportion():
    point, low, high = cd.wilson_interval(3, 10)
    assert point == pytest.approx(0.3)
    assert 0.0 <= low < point < high <= 1.0


def test_wilson_defined_at_zero_and_one():
    p0, low0, high0 = cd.wilson_interval(0, 12)
    assert p0 == 0.0 and low0 == pytest.approx(0.0, abs=1e-12) and high0 > 0.0
    p1, low1, high1 = cd.wilson_interval(12, 12)
    assert p1 == 1.0 and high1 == 1.0 and low1 < 1.0


def test_wilson_empty_sample():
    assert cd.wilson_interval(0, 0) is None


def make_sample(early_loose, total):
    records = []
    for i in range(total):
        if i < early_loose:
            records += patrol(f"e{i}", [(1, 3, False), (2, 5, True)])
        else:
            records += patrol(f"t{i}", [(1, 7, False), (2, 14, False)])
    return records


def test_decide_confident_majority_loose_picks_day_seven():
    # 15/20 = 0.75 -> Wilson 95% lower bound stays above 0.5.
    stat = cd.estimate(make_sample(15, 20))
    assert stat["low"] > 0.5
    slot, basis, reason = cd.decide(stat)
    assert slot == 7
    assert basis == cd.MAJORITY_LOOSE_EARLY
    assert reason


def test_decide_confident_minority_loose_picks_day_fourteen():
    # 2/12 -> Wilson 95% upper bound stays below 0.5.
    stat = cd.estimate(make_sample(2, 12))
    assert stat["high"] < 0.5
    slot, basis, reason = cd.decide(stat)
    assert slot == 14
    assert basis == cd.MAJORITY_TIGHT_EARLY
    assert reason


def test_decide_uncertain_interval_straddling_half_uses_point_estimate():
    # A single tag each way: interval straddles 0.5; point == 0.5 -> not over half -> day 14.
    stat = cd.estimate(make_sample(1, 2))
    assert stat["low"] < 0.5 < stat["high"]
    slot, basis, reason = cd.decide(stat)
    assert basis == cd.UNCERTAIN
    assert slot == 14
    assert reason

    # Point above half while still uncertain leans to the early slot.
    stat2 = cd.estimate(make_sample(4, 7))
    assert stat2["low"] < 0.5 < stat2["high"] and stat2["point"] > 0.5
    slot2, basis2, _ = cd.decide(stat2)
    assert slot2 == 7 and basis2 == cd.UNCERTAIN


def test_decide_no_history_defaults_late_with_reason():
    stat = cd.estimate([])
    slot, basis, reason = cd.decide(stat)
    assert slot == 14
    assert basis == cd.NO_HISTORY
    assert stat["low"] is None and reason


def test_service_date_offsets_and_rejects_unknown_slot():
    signed = date(2026, 12, 1)
    assert cd.service_date(signed, 7) == date(2026, 12, 8)
    assert cd.service_date(signed, 14) == date(2026, 12, 15)
    with pytest.raises(ValueError):
        cd.service_date(signed, 10)
    # The input date is never mutated.
    assert signed == date(2026, 12, 1)
    assert isinstance(cd.service_date(signed, 7), date)
    assert cd.service_date(signed, 7) - signed == timedelta(days=7)
