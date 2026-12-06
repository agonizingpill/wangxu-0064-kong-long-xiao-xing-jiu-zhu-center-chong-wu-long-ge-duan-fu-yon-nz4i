"""Orchestration tests for clip_service using in-memory fixtures (no PostgreSQL)."""
from datetime import date, datetime, timedelta, timezone

import pytest

from core.errors import DomainError
from domain import clip_service as cs
from domain.contracts import ClipPatrolInput


class Fetcher:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class FakeConn:
    """Captures write statements; reads are served by the monkeypatched seams."""

    def __init__(self):
        self.appointment_inserts = []
        self.patrol_inserts = []

    def execute(self, sql, params=None):
        if "INSERT INTO clip_service_appointments" in sql:
            (tag, slot, service_on, family, sample, loosened,
             point, low, high, basis, reason, actor) = params
            row = {"tag": tag, "service_day": slot, "service_on": service_on,
                   "rail_family": family, "sample_tags": sample, "loosened_tags": loosened,
                   "ratio_point": point, "ratio_low": low, "ratio_high": high,
                   "decision_basis": basis, "decision_reason": reason, "decided_by": actor,
                   "decided_at": datetime.now(timezone.utc)}
            self.appointment_inserts.append(row)
            return Fetcher(row)
        if "INSERT INTO clip_patrol_records" in sql:
            tag, seq, observed_on, loose, actor = params
            row = {"id": 1, "tag": tag, "patrol_seq": seq, "observed_on": observed_on,
                   "clip_loose": loose, "recorded_by": actor}
            self.patrol_inserts.append(row)
            return Fetcher(row)
        raise AssertionError(f"unexpected SQL through FakeConn: {sql[:40]}")


def tag_row(family="hook", signed=None):
    return {"candidate": "TAG-1", "rail_family": family,
            "signed_at": signed or datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)}


def history(early_loose, total):
    rows = []
    for i in range(total):
        if i < early_loose:
            rows += [{"tag": f"e{i}", "seq": 1, "day": 3, "loose": False},
                     {"tag": f"e{i}", "seq": 2, "day": 5, "loose": True}]
        else:
            rows += [{"tag": f"t{i}", "seq": 1, "day": 7, "loose": False},
                     {"tag": f"t{i}", "seq": 2, "day": 14, "loose": False}]
    return rows


@pytest.fixture
def patched(monkeypatch):
    state = {"existing": None, "history": [], "tag": tag_row()}

    def fake_tag(_conn, _code, lock=False):
        return state["tag"]

    monkeypatch.setattr(cs, "_signed_tag", fake_tag)
    monkeypatch.setattr(cs, "_appointment", lambda _conn, _code, lock=False: state["existing"])
    monkeypatch.setattr(cs, "_family_patrols",
                        lambda _conn, _family, _exclude: state["history"])
    return state


def test_plan_confident_majority_books_day_seven_and_persists_range(patched):
    patched["history"] = history(15, 20)
    conn = FakeConn()
    created, row = cs.plan_appointment(conn, "TAG-1", "admin")
    assert created is True
    assert row["service_day"] == 7
    assert row["service_on"] == date(2026, 12, 8)
    assert row["ratio_low"] > 0.5
    assert row["decision_basis"] == "majority_loose_early"
    assert len(conn.appointment_inserts) == 1


def test_plan_confident_minority_books_day_fourteen(patched):
    patched["history"] = history(2, 12)
    conn = FakeConn()
    created, row = cs.plan_appointment(conn, "TAG-1", "admin")
    assert created is True and row["service_day"] == 14
    assert row["service_on"] == date(2026, 12, 15)
    assert row["ratio_high"] < 0.5
    assert row["decision_basis"] == "majority_tight_early"


def test_plan_no_history_defaults_late_with_null_range(patched):
    conn = FakeConn()
    created, row = cs.plan_appointment(conn, "TAG-1", "admin")
    assert created is True
    assert row["service_day"] == 14 and row["decision_basis"] == "no_history"
    assert row["ratio_point"] is None and row["ratio_low"] is None and row["ratio_high"] is None


def test_retry_returns_stored_appointment_without_recomputing_or_changing_date(patched):
    stored = {"tag": "TAG-1", "service_day": 14, "service_on": date(2026, 12, 15),
              "rail_family": "hook", "sample_tags": 0, "loosened_tags": 0,
              "ratio_point": None, "ratio_low": None, "ratio_high": None,
              "decision_basis": "no_history", "decision_reason": "x",
              "decided_by": "admin", "decided_at": datetime.now(timezone.utc)}
    patched["existing"] = stored
    # Even if late patrols now suggest day 7, the booked date must not move.
    patched["history"] = history(15, 20)
    conn = FakeConn()
    created, row = cs.plan_appointment(conn, "TAG-1", "operator")
    assert created is False
    assert row is stored
    assert row["service_day"] == 14 and row["service_on"] == date(2026, 12, 15)
    assert conn.appointment_inserts == []


def test_plan_unknown_tag_is_404(monkeypatch):
    monkeypatch.setattr(cs, "_signed_tag", lambda *_a, **_k: None)
    with pytest.raises(DomainError) as exc:
        cs.plan_appointment(FakeConn(), "MISSING", "admin")
    assert exc.value.status == 404


def test_add_patrol_rejects_future_and_pre_signing_dates(patched):
    conn = FakeConn()
    future = ClipPatrolInput(patrol_seq=1, observed_on=date.today() + timedelta(days=1),
                             clip_loose=False)
    with pytest.raises(DomainError) as exc:
        cs.add_patrol(conn, "TAG-1", future, "operator")
    assert exc.value.status == 422

    pre_sign = ClipPatrolInput(patrol_seq=1, observed_on=date(2026, 11, 30), clip_loose=False)
    with pytest.raises(DomainError) as exc:
        cs.add_patrol(conn, "TAG-1", pre_sign, "operator")
    assert exc.value.status == 422
    assert conn.patrol_inserts == []


def test_add_patrol_appends_late_backdated_reading(patched):
    conn = FakeConn()
    observed = date.today() - timedelta(days=1)
    body = ClipPatrolInput(patrol_seq=2, observed_on=observed, clip_loose=True)
    row = cs.add_patrol(conn, "TAG-1", body, "operator")
    assert row["clip_loose"] is True and row["patrol_seq"] == 2
    assert len(conn.patrol_inserts) == 1


def test_add_patrol_unknown_tag_is_404(monkeypatch):
    monkeypatch.setattr(cs, "_signed_tag", lambda *_a, **_k: None)
    body = ClipPatrolInput(patrol_seq=1, observed_on=date.today(), clip_loose=False)
    with pytest.raises(DomainError) as exc:
        cs.add_patrol(conn := FakeConn(), "MISSING", body, "admin")
    assert exc.value.status == 404 and conn.patrol_inserts == []


def test_serialize_handles_null_and_populated_ranges():
    assert cs.serialize(None) is None
    signed = datetime.now(timezone.utc)
    null_row = {"tag": "t", "service_day": 14, "service_on": date(2026, 12, 15),
                "rail_family": "hook", "sample_tags": 0, "loosened_tags": 0,
                "ratio_point": None, "ratio_low": None, "ratio_high": None,
                "decision_basis": "no_history", "decision_reason": "x",
                "decided_by": "admin", "decided_at": signed}
    payload = cs.serialize(null_row)
    assert payload["loose_clip_ratio"] == {"point": None, "range": None}
    assert payload["service_on"] == date(2026, 12, 15)

    populated = dict(null_row, ratio_point=0.75, ratio_low=0.55, ratio_high=0.88)
    payload = cs.serialize(populated)
    assert payload["loose_clip_ratio"]["point"] == 0.75
    assert payload["loose_clip_ratio"]["range"] == [0.55, 0.88]
