"""Pure clip-loosening statistics and the day-7/day-14 teardown scheduling rule.

This module deliberately imports neither the database nor any web framework so the
scheduling policy can be unit-tested in isolation. Records passed in are plain
dicts shaped as ``{"tag", "seq", "day", "loose"}`` where ``day`` is the patrol
offset in days from the tag signing date and ``loose`` is the clip state.
"""
from datetime import timedelta
from math import sqrt

EARLY_DAY = 7
LATE_DAY = 14
SERVICE_SLOTS = (EARLY_DAY, LATE_DAY)

# Standard normal 97.5% quantile for a two-sided 95% Wilson score interval.
Z_95 = 1.959963984540054

MAJORITY_LOOSE_EARLY = "majority_loose_early"
MAJORITY_TIGHT_EARLY = "majority_tight_early"
UNCERTAIN = "uncertain"
NO_HISTORY = "no_history"


def first_loose_day(tag_records):
    """Day offset of the first loose reading for one tag, in patrol sequence order.

    Returns ``None`` when every reading is tight: the clip is still tight at the
    last patrol (right-censored), so no loosening interval is ever opened.
    """
    for record in tag_records:
        if record["loose"]:
            return record["day"]
    return None


def group_by_tag(records):
    """Order each tag's readings by patrol sequence (the authoritative chronology)."""
    groups = {}
    for record in records:
        groups.setdefault(record["tag"], []).append(record)
    for rows in groups.values():
        rows.sort(key=lambda item: (item["day"], item["seq"]))
    return groups


def loosened_within(records, day=EARLY_DAY):
    """Count tags whose first loose reading happens on or before ``day``.

    The window from the last tight reading to the first loose reading counts once.
    A tag that first loosens after the window is not counted as loose inside it, and
    an always-tight tag stays in the denominator without joining the loose count.
    """
    groups = group_by_tag(records)
    loosened = 0
    for rows in groups.values():
        first_loose = first_loose_day(rows)
        if first_loose is not None and first_loose <= day:
            loosened += 1
    return loosened, len(groups)


def wilson_interval(loose, total, z=Z_95):
    """Wilson score interval for a binomial proportion; well-defined at 0 and 1."""
    if total <= 0:
        return None
    point = loose / total
    z_squared = z * z
    denominator = 1 + z_squared / total
    center = (point + z_squared / (2 * total)) / denominator
    margin = (
        z
        * sqrt((point * (1 - point) / total) + (z_squared / (4 * total * total)))
        / denominator
    )
    return point, max(0.0, center - margin), min(1.0, center + margin)


def estimate(records, day=EARLY_DAY):
    """First-week loosening proportion and its confidence range for one rail family."""
    loosened, total = loosened_within(records, day)
    interval = wilson_interval(loosened, total)
    if interval is None:
        return {"sample_tags": 0, "loosened": 0, "point": None, "low": None, "high": None}
    point, low, high = interval
    return {
        "sample_tags": total,
        "loosened": loosened,
        "point": point,
        "low": low,
        "high": high,
    }


def decide(stat):
    """Pick a service slot from the estimated first-week loosening proportion.

    * Confident a majority loosen early  -> day 7, so loose clips do not hang another week.
    * Confident a majority stay tight     -> day 14, so still-tight bayonets are not worn early.
    * The interval straddles one half      -> uncertain; use the point estimate and explain.
    * No same-family history at all        -> day 14 with an explicit no-history reason.
    """
    if stat["sample_tags"] == 0 or stat["low"] is None:
        return LATE_DAY, NO_HISTORY, (
            "同栏型旧牌暂无巡查记录，无法估计头七天松夹比例，默认安排第14天拆检"
        )
    low, high, point = stat["low"], stat["high"], stat["point"]
    if low > 0.5:
        return EARLY_DAY, MAJORITY_LOOSE_EARLY, (
            f"头七天松夹比例95%置信下界{low:.3f}仍过半，多数卡口提早松脱，"
            "安排第7天拆检，避免松夹多挂一周"
        )
    if high < 0.5:
        return LATE_DAY, MAJORITY_TIGHT_EARLY, (
            f"头七天松夹比例95%置信上界{high:.3f}仍不过半，多数卡口仍紧，"
            "安排第14天拆检，避免早拆磨损尚紧的卡口"
        )
    if point > 0.5:
        return EARLY_DAY, UNCERTAIN, (
            f"比例区间{low:.3f}–{high:.3f}跨过半数，不能确定过半；"
            f"点估计{point:.3f}偏高，仍选第7天拆检，建议人工复核"
        )
    return LATE_DAY, UNCERTAIN, (
        f"比例区间{low:.3f}–{high:.3f}跨过半数，不能确定不过半；"
        f"点估计{point:.3f}未过半，选第14天拆检，建议人工复核"
    )


def service_date(signed_on, slot):
    """Calendar date of the one-time teardown inspection for a tag signed on ``signed_on``."""
    if slot not in SERVICE_SLOTS:
        raise ValueError("service slot must be day 7 or day 14")
    return signed_on + timedelta(days=slot)
