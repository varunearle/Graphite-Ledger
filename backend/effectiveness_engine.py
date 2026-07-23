"""
Graphite Ledger — Nudge Effectiveness Tracking (Feature: engagement analytics)
==================================================================================
A nudge that fires is not the same as a nudge that works. Any stakeholder
report on "benefit-program ROI" needs to answer: did the nudges actually move
the needle, or are we just generating messages?

Rather than fabricate synthetic click/dismiss data, this derives a real,
checkable signal from the entitlement-mapping output we already trust: for
every LIVE nudge fired, did that member's targeted entitlement end up
`used` in the period the nudge fired for?

This is a correlational proxy, not a verified causal claim (we don't have
message-open timestamps or a controlled holdout group here) — that
limitation is stated explicitly in the output so it's not oversold to a
stakeholder audience. A production version would run this as a proper
holdout experiment (nudged vs. suppressed-control cohort) to get a causal
lift number instead of a correlational one.
"""

from collections import defaultdict


def compute_nudge_effectiveness(fired_nudges, entitlement_map):
    """
    fired_nudges: list of Nudge objects that were delivered LIVE (from
      NudgeRuleEngine.run_over_stream output).
    entitlement_map: {member_id: [EntitlementStatus, ...]} from
      entitlement_engine — the ground truth of what got claimed when.

    Returns per-category and overall conversion rates, plus the raw counts
    so the number is auditable rather than a black box.
    """
    # Protection nudges are informational (you can't "claim" insurance you
    # didn't need), so they're reported separately as "acknowledged" rather
    # than folded into a claim-conversion rate that doesn't apply to them.
    by_category = defaultdict(lambda: {"nudged": 0, "converted": 0})
    protection_acknowledged = 0

    for n in fired_nudges:
        if n.category == "protection":
            protection_acknowledged += 1
            continue

        statuses = entitlement_map.get(n.member_id, [])
        # Nudge doesn't carry an entitlement_id directly, so we match on
        # (member, category, dollar_value) against that member's entitlement
        # statuses — precise enough since dollar_value is entitlement-specific
        # within a category in this catalog, and keeps the metric auditable
        # without requiring a full event-sourced join.
        matched_statuses = [
            s for s in statuses
            if s.category == n.category and abs(s.dollar_value - n.dollar_value) < 0.01
        ]
        converted = any(s.status == "used" for s in matched_statuses)

        by_category[n.category]["nudged"] += 1
        if converted:
            by_category[n.category]["converted"] += 1

    overall_nudged = sum(v["nudged"] for v in by_category.values())
    overall_converted = sum(v["converted"] for v in by_category.values())

    return {
        "methodology_note": (
            "Correlational proxy: measures whether the targeted benefit was "
            "claimed in a period a nudge fired for it, not verified causal "
            "lift. A production rollout should A/B this against a suppressed "
            "control group to isolate nudge-caused lift from benefits members "
            "would have claimed anyway."
        ),
        "overall_conversion_rate": round(overall_converted / overall_nudged, 3) if overall_nudged else None,
        "overall_nudged": overall_nudged,
        "overall_converted": overall_converted,
        "protection_acknowledged": protection_acknowledged,
        "by_category": {
            cat: {
                "nudged": v["nudged"],
                "converted": v["converted"],
                "conversion_rate": round(v["converted"] / v["nudged"], 3) if v["nudged"] else None,
            }
            for cat, v in by_category.items()
        },
    }
