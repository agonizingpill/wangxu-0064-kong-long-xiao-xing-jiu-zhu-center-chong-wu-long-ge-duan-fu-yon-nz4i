"""Clip patrol history and the idempotent day-7/day-14 teardown appointment.

Late patrol readings are append-only reference data: adding one never alters an
appointment that was already booked for an older tag. A tag's own appointment is
computed from the other same-rail-family tags and stored once; retries return the
stored row instead of recomputing, so the date can never silently change.
"""
from datetime import date

from core.errors import DomainError
from domain import clip_decision as decision

# Thin data-access seams kept as module-level functions so the orchestration can be
# exercised with in-memory fixtures without standing up PostgreSQL.
def _signed_tag(conn, code, lock=False):
    query = (
        "SELECT t.candidate, t.signed_at, d.rail_family "
        "FROM divider_reuse_tags t JOIN stock_dividers d ON d.code = t.divider "
        "WHERE t.candidate = %s"
    )
    if lock:
        query += " FOR UPDATE"
    return conn.execute(query, (code,)).fetchone()


def _family_patrols(conn, rail_family, exclude_tag):
    return conn.execute(
        """
        SELECT p.tag AS tag, p.patrol_seq AS seq,
               (p.observed_on - t.signed_at::date) AS day, p.clip_loose AS loose
        FROM clip_patrol_records p
        JOIN divider_reuse_tags t ON t.candidate = p.tag
        JOIN stock_dividers d ON d.code = t.divider
        WHERE d.rail_family = %s AND p.tag <> %s
        ORDER BY p.tag, p.patrol_seq
        """,
        (rail_family, exclude_tag),
    ).fetchall()


def _appointment(conn, code, lock=False):
    query = "SELECT * FROM clip_service_appointments WHERE tag = %s"
    if lock:
        query += " FOR UPDATE"
    return conn.execute(query, (code,)).fetchone()


def _patrols(conn, code):
    return conn.execute(
        "SELECT * FROM clip_patrol_records WHERE tag = %s ORDER BY patrol_seq", (code,)
    ).fetchall()


def require_tag(conn, code):
    tag = _signed_tag(conn, code)
    if tag is None:
        raise DomainError(404, "Signed reuse tag not found; patrol history follows a released tag")
    return tag


def add_patrol(conn, code, body, actor):
    tag = require_tag(conn, code)
    today = date.today()
    if body.observed_on > today:
        raise DomainError(422, "Patrol observation date cannot be in the future")
    if body.observed_on < tag["signed_at"].date():
        raise DomainError(422, "Patrol observation cannot predate the tag signing date")
    return conn.execute(
        """
        INSERT INTO clip_patrol_records(tag, patrol_seq, observed_on, clip_loose, recorded_by)
        VALUES (%s, %s, %s, %s, %s) RETURNING *
        """,
        (code, body.patrol_seq, body.observed_on, body.clip_loose, actor),
    ).fetchone()


def list_patrols(conn, code):
    require_tag(conn, code)
    return _patrols(conn, code)


def plan_appointment(conn, code, actor):
    tag = _signed_tag(conn, code, lock=True)
    if tag is None:
        raise DomainError(404, "Signed reuse tag not found; schedule the teardown after release")

    existing = _appointment(conn, code)
    if existing is not None:
        # Retries and late-arriving patrols must never move an already booked date.
        return False, existing

    history = [dict(row) for row in _family_patrols(conn, tag["rail_family"], code)]
    stat = decision.estimate(history)
    slot, basis, reason = decision.decide(stat)
    service_on = decision.service_date(tag["signed_at"].date(), slot)

    row = conn.execute(
        """
        INSERT INTO clip_service_appointments(
            tag, service_day, service_on, rail_family, sample_tags, loosened_tags,
            ratio_point, ratio_low, ratio_high, decision_basis, decision_reason, decided_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """,
        (code, slot, service_on, tag["rail_family"], stat["sample_tags"], stat["loosened"],
         stat["point"], stat["low"], stat["high"], basis, reason, actor),
    ).fetchone()
    return True, row


def get_appointment(conn, code):
    require_tag(conn, code)
    return _appointment(conn, code)


def serialize(row):
    if row is None:
        return None
    return {
        "tag": row["tag"],
        "service_day": row["service_day"],
        "service_on": row["service_on"],
        "rail_family": row["rail_family"],
        "sample_tags": row["sample_tags"],
        "loosened_tags": row["loosened_tags"],
        "loose_clip_ratio": {
            "point": None if row["ratio_point"] is None else float(row["ratio_point"]),
            "range": None if row["ratio_low"] is None or row["ratio_high"] is None
            else [float(row["ratio_low"]), float(row["ratio_high"])],
        },
        "decision_basis": row["decision_basis"],
        "decision_reason": row["decision_reason"],
        "decided_by": row["decided_by"],
        "decided_at": row["decided_at"],
    }
