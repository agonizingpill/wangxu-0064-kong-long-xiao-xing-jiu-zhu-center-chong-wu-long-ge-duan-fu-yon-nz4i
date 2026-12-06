"""Prepare Luhua's vacated (or held) fixtures and reference divider measurements."""
from datetime import datetime, timedelta, timezone
from random import Random

from psycopg.types.json import Jsonb

# Signed historical tags used as the same-rail-family clip-patrol reference cohort.
# hook: 15 of 20 loosen within the first week -> confident majority -> day 7.
# slide: 2 of 12 loosen within the first week -> confident minority -> day 14.
CLIP_HISTORY = (
    ("hook", 20, 15, 390, 4),
    ("slide", 12, 2, 398, 6),
)
EARLY_LOOSE_DAYS = (3, 5, 7)


def seed(conn):
    conn.execute(
        """
        INSERT INTO cage_positions(code,room,rail_width_mm,rail_family,empty_confirmed) VALUES
          ('LH-CAGE-01','芦花救助站后区空位',390,'hook',true),
          ('LH-CAGE-02','芦花救助站后区空位',398,'slide',true),
          ('LH-CAGE-HOLD','芦花救助站暂缓区',390,'hook',false) ON CONFLICT(code) DO NOTHING
        """
    )
    conn.execute(
        """
        INSERT INTO stock_dividers(code,divider_width_mm,rail_family,mounting_clips,stock_ref) VALUES
          ('DIV-A390',390,'hook',4,'DIV-RACK-48'),('DIV-B398',398,'slide',6,'DIV-RACK-55'),
          ('DIV-W410',410,'hook',4,'DIV-RACK-62') ON CONFLICT(code) DO NOTHING
        """
    )
    rng = Random(6403)
    with conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO clean_load_references(reference,rail_family,fixture_n,deflection_mm,sanitation_batch)
            VALUES(%s,%s,30,%s,%s) ON CONFLICT(reference) DO NOTHING
            """,
            [
                (f"{rail.upper()}-REF-{ix:02}", rail, round(1.15 + shift + rng.lognormvariate(-.17, .24), 3),
                 f"WIPE-B{ix % 3}")
                for rail, shift in (("hook", 0), ("slide", .3)) for ix in range(36)
            ],
        )
    _seed_clip_history(conn)


def _seed_clip_history(conn):
    """Backfill complete signed dossiers plus patrol readings for older reuse tags."""
    if conn.execute("SELECT 1 FROM cage_positions WHERE code = 'HIST-HOOK-00'").fetchone():
        return
    signed_at = datetime.now(timezone.utc) - timedelta(days=30)
    signed_date = signed_at.date()
    for family, total, early_loose, width, clips in CLIP_HISTORY:
        for index in range(total):
            suffix = f"{'H' if family == 'hook' else 'S'}{index:02}"
            cage = f"HIST-{family.upper()}-{index:02}"
            divider = f"HIST-DIV-{suffix}"
            tag = f"HIST-TAG-{suffix}"
            conn.execute(
                "INSERT INTO cage_positions(code,room,rail_width_mm,rail_family,empty_confirmed) "
                "VALUES(%s,%s,%s,%s,true) ON CONFLICT DO NOTHING",
                (cage, "芦花救助站历史复用栏", width, family),
            )
            conn.execute(
                "INSERT INTO stock_dividers(code,divider_width_mm,rail_family,mounting_clips,stock_ref) "
                "VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (divider, width, family, clips, f"HIST-RACK-{suffix}"),
            )
            conn.execute(
                "INSERT INTO divider_candidates(code,position,divider,attempted_by) VALUES(%s,%s,%s,'admin')",
                (tag, cage, divider),
            )
            wipe = conn.execute(
                "INSERT INTO empty_wipe_slips(candidate,station_ref,empty_seen,wipe_completed,"
                "rinse_completed,verified_by) VALUES(%s,%s,true,true,true,'admin') RETURNING id",
                (tag, f"HIST-WIPE-{suffix}"),
            ).fetchone()
            load = conn.execute(
                "INSERT INTO load_measurements(candidate,wipe,gauge_ref,fixture_n,deflection_mm,measured_by) "
                "VALUES(%s,%s,%s,30,1.8,'admin') RETURNING id",
                (tag, wipe["id"], f"HIST-GAUGE-{suffix}"),
            ).fetchone()
            conn.execute(
                "INSERT INTO jobs(kind,payload,status,result,completed_at) VALUES('screen_empty_cage_fixture',"
                "%s,'succeeded',%s,%s)",
                (Jsonb({"candidate": tag, "measurement": load["id"]}),
                 Jsonb({"candidate": tag, "measurement": load["id"], "rail_family": family,
                        "finding": "within_reference", "reference_sha256": "seed-history"}),
                 signed_at),
            )
            job = conn.execute("SELECT id FROM jobs WHERE kind='screen_empty_cage_fixture' "
                               "ORDER BY id DESC LIMIT 1").fetchone()
            per_side = clips // 2
            conn.execute(
                "INSERT INTO divider_reuse_tags(candidate,position,divider,load_id,project_job,front_clips,"
                "back_clips,bin_tag,signed_by,signed_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'admin',%s)",
                (tag, cage, divider, load["id"], job["id"], per_side, per_side,
                 f"HIST-BIN-{suffix}", signed_at),
            )
            readings = _history_readings(index, index < early_loose, signed_date)
            conn.executemany(
                "INSERT INTO clip_patrol_records(tag,patrol_seq,observed_on,clip_loose,recorded_by) "
                "VALUES(%s,%s,%s,%s,'admin') ON CONFLICT DO NOTHING",
                [(tag, seq, day_date, loose) for seq, day_date, loose in readings],
            )


def _history_readings(index, early_loose, signed_date):
    if not early_loose:
        return [(1, signed_date + timedelta(days=7), False),
                (2, signed_date + timedelta(days=14), False)]
    first_loose = EARLY_LOOSE_DAYS[index % len(EARLY_LOOSE_DAYS)]
    if first_loose == 3:
        return [(1, signed_date + timedelta(days=3), True)]
    return [(1, signed_date + timedelta(days=3), False),
            (2, signed_date + timedelta(days=first_loose), True)]
