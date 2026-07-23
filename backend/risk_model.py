"""
Graphite Ledger — Retention Risk Scoring (Feature: churn-risk model)
=========================================================================
The original portfolio rollup flagged "at risk" members with a single
absolute threshold (utilization < 40%). That's too blunt to act on: it
doesn't distinguish a member who's always been a low-utilizer from one who's
actively disengaging, it can't be explained factor-by-factor to a
stakeholder, and — as this dataset surfaced during testing — an absolute
cutoff breaks down when a systematic quirk in the underlying accounting
(e.g. lounge-visit value being counted every month whether or not travel
happened that month) depresses everyone's utilization roughly equally. An
absolute threshold in that case flags the entire cohort as high-risk, which
is useless for triage. This scores members RELATIVE to their own portfolio
instead — percentile rank, not raw ratio — so the score answers "who is
worse off than their peers", which is what a retention team can actually
act on regardless of dataset-wide quirks.

Three explainable, independently inspectable factors:

  1. Utilization percentile  (40% weight) — this member's utilization rank
     among the cohort. Lowest percentile = highest risk.
  2. Unclaimed-value trend    (40% weight) — is unclaimed value rising cycle
     over cycle (disengaging) or falling (re-engaging)? A leading indicator
     a single-cycle snapshot misses entirely, and it's self-relative (each
     member compared only to their own history), so it isn't affected by
     any cohort-wide accounting quirk.
  3. Unclaimed-value percentile (20% weight) — this member's raw unclaimed
     dollars, ranked against the cohort rather than divided by a raw max
     (which one outlier member could otherwise distort for everyone else).

No ML library is used deliberately — this is a transparent weighted rubric,
not a trained model, so every score ships with its factor breakdown rather
than being a black box.
"""

from collections import defaultdict


def _sorted_periods(entitlement_statuses):
    return sorted({s.period_label for s in entitlement_statuses if "-" in s.period_label})


def _unclaimed_by_period(entitlement_statuses):
    totals = defaultdict(float)
    for s in entitlement_statuses:
        if s.status == "unclaimed" and "-" in s.period_label:
            totals[s.period_label] += s.dollar_value
    return totals


def compute_trend_factor(entitlement_statuses):
    """
    Compares the average unclaimed value in the most recent half of the
    observed monthly cycles against the earlier half, for THIS member only
    (self-relative, unaffected by cohort-wide accounting quirks). Returns a
    value in [-1, 1]: positive means unclaimed value is RISING (worsening),
    negative means it's FALLING (improving). Returns 0.0 (neutral) if there
    isn't enough history to compare.
    """
    periods = _sorted_periods(entitlement_statuses)
    if len(periods) < 4:
        return 0.0, None, None  # not enough cycles for a meaningful trend

    unclaimed = _unclaimed_by_period(entitlement_statuses)
    mid = len(periods) // 2
    early_periods, recent_periods = periods[:mid], periods[mid:]
    early_avg = sum(unclaimed.get(p, 0.0) for p in early_periods) / len(early_periods)
    recent_avg = sum(unclaimed.get(p, 0.0) for p in recent_periods) / len(recent_periods)

    denom = max(early_avg, recent_avg, 1.0)
    trend = (recent_avg - early_avg) / denom
    trend = max(-1.0, min(1.0, trend))
    return trend, round(early_avg, 2), round(recent_avg, 2)


def _percentile_ranks(values_by_id):
    """
    values_by_id: {id: numeric value}. Returns {id: percentile in [0,1]},
    where 0 = lowest value in the set, 1 = highest. Ties share the same rank
    position (average-rank method) so identical values don't get arbitrarily
    split apart.
    """
    if not values_by_id:
        return {}
    items = list(values_by_id.items())
    n = len(items)
    if n == 1:
        return {items[0][0]: 0.5}  # nothing to rank against — neutral

    sorted_items = sorted(items, key=lambda kv: kv[1])
    ranks = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and sorted_items[j + 1][1] == sorted_items[i][1]:
            j += 1
        avg_rank = (i + j) / 2
        for k in range(i, j + 1):
            ranks[sorted_items[k][0]] = avg_rank / (n - 1)
        i = j + 1
    return ranks


def compute_member_risk(member_id, entitlement_statuses, valuation,
                         utilization_percentile=None, unclaimed_percentile=None):
    """
    utilization_percentile / unclaimed_percentile: this member's percentile
    rank (0-1) within the cohort, supplied by compute_portfolio_risk. If
    omitted (e.g. scoring a single member with no cohort context), falls
    back to a neutral 0.5 — the factor becomes a no-op rather than
    misleadingly confident.
    """
    utilization = valuation["utilization_rate"]
    util_pct = utilization_percentile if utilization_percentile is not None else 0.5
    unclaimed_pct = unclaimed_percentile if unclaimed_percentile is not None else 0.5

    # Factor 1: utilization percentile — lower rank than peers = higher risk.
    util_risk = 1 - util_pct

    # Factor 2: trend — rising unclaimed value = higher risk. Self-relative.
    trend_raw, early_avg, recent_avg = compute_trend_factor(entitlement_statuses)
    trend_risk = (trend_raw + 1) / 2  # remap [-1,1] -> [0,1]

    # Factor 3: unclaimed-value percentile — ranked against peers, not
    # divided by a raw max that one outlier could distort.
    magnitude_risk = unclaimed_pct

    score_0_1 = 0.40 * util_risk + 0.40 * trend_risk + 0.20 * magnitude_risk
    score = round(score_0_1 * 100, 1)

    if score >= 70:
        tier = "critical"
    elif score >= 50:
        tier = "high"
    elif score >= 30:
        tier = "medium"
    else:
        tier = "low"

    return {
        "member_id": member_id,
        "risk_score": score,
        "risk_tier": tier,
        "factors": {
            "utilization": {
                "value": utilization,
                "percentile_vs_cohort": round(util_pct, 3),
                "risk_contribution": round(0.40 * util_risk * 100, 1),
                "note": "This member's benefit utilization ranked against the rest of the cohort — lower rank increases risk.",
            },
            "trend": {
                "value": round(trend_raw, 3),
                "early_cycle_avg_unclaimed": early_avg,
                "recent_cycle_avg_unclaimed": recent_avg,
                "risk_contribution": round(0.40 * trend_risk * 100, 1),
                "note": (
                    "Rising unclaimed value across this member's own cycles increases risk — "
                    "a leading indicator a flat utilization snapshot alone would miss."
                    if early_avg is not None else
                    "Not enough billing cycles yet to compute a trend; scored neutral."
                ),
            },
            "magnitude": {
                "value": valuation["lifetime_unclaimed"],
                "percentile_vs_cohort": round(unclaimed_pct, 3),
                "risk_contribution": round(0.20 * magnitude_risk * 100, 1),
                "note": "Raw unclaimed dollars, ranked against the rest of the cohort rather than divided by a single outlier's value.",
            },
        },
    }


def compute_portfolio_risk(members, entitlement_map, valuations):
    utilization_by_id = {
        m.member_id: valuations[m.member_id]["utilization_rate"]
        for m in members if valuations[m.member_id]["utilization_rate"] is not None
    }
    unclaimed_by_id = {m.member_id: valuations[m.member_id]["lifetime_unclaimed"] for m in members}

    utilization_percentiles = _percentile_ranks(utilization_by_id)
    unclaimed_percentiles = _percentile_ranks(unclaimed_by_id)

    results = {}
    for m in members:
        mid = m.member_id
        results[mid] = compute_member_risk(
            mid, entitlement_map.get(mid, []), valuations[mid],
            utilization_percentile=utilization_percentiles.get(mid),
            unclaimed_percentile=unclaimed_percentiles.get(mid, 0.5),
        )
    return results
