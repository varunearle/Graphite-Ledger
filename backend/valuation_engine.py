"""
Graphite Ledger — Dollar-Value Quantification Engine
========================================================
Task 2 of the brief: converts entitlement-mapping output into the core
"value left on the table" metric, updated per billing cycle, plus a
running lifetime figure per card member.

Output shape (per member):
{
  "member_id": "M-1000",
  "current_cycle": "2026-06",
  "current_cycle_unclaimed": 42.00,
  "lifetime_unclaimed": 187.00,
  "lifetime_used": 310.00,
  "utilization_rate": 0.62,          # used / (used + unclaimed), credit+lounge only
  "armed_protection_value": 500.00,  # coverage held in reserve, reported separately
  "by_category": {
      "credit": {"used": 120.0, "unclaimed": 90.0},
      "lounge": {"used": 130.0, "unclaimed": 0.0},
      "protection": {"armed_unused": 500.0}
  },
  "top_unclaimed": [ {...top 3...} ]
}
"""

from collections import defaultdict


def quantify_member(member_id, entitlement_statuses, current_cycle_label):
    lifetime_used = 0.0
    lifetime_unclaimed = 0.0
    armed_protection_value = 0.0
    current_cycle_unclaimed = 0.0
    by_category = defaultdict(lambda: defaultdict(float))

    unclaimed_records = []

    for rec in entitlement_statuses:
        if rec.status == "used":
            value = rec.dollar_value * max(rec.use_count, 1) if rec.category == "lounge" else rec.dollar_value
            lifetime_used += value
            by_category[rec.category]["used"] += value
        elif rec.status == "unclaimed":
            lifetime_unclaimed += rec.dollar_value
            by_category[rec.category]["unclaimed"] += rec.dollar_value
            unclaimed_records.append(rec)
            if rec.period_label == current_cycle_label:
                current_cycle_unclaimed += rec.dollar_value
        elif rec.status == "armed_unused":
            armed_protection_value += rec.dollar_value
            by_category[rec.category]["armed_unused"] += rec.dollar_value

    denom = lifetime_used + lifetime_unclaimed
    utilization_rate = round(lifetime_used / denom, 3) if denom > 0 else None

    # Top 3 unclaimed: prioritize current-cycle items first (most actionable),
    # then highest dollar value, so the member sees what they can still act on.
    unclaimed_records.sort(key=lambda r: (r.period_label != current_cycle_label, -r.dollar_value))
    top_unclaimed = [
        {
            "entitlement_id": r.entitlement_id,
            "name": r.name,
            "category": r.category,
            "period": r.period_label,
            "dollar_value": r.dollar_value,
            "is_current_cycle": r.period_label == current_cycle_label,
        }
        for r in unclaimed_records[:3]
    ]

    return {
        "member_id": member_id,
        "current_cycle": current_cycle_label,
        "current_cycle_unclaimed": round(current_cycle_unclaimed, 2),
        "lifetime_unclaimed": round(lifetime_unclaimed, 2),
        "lifetime_used": round(lifetime_used, 2),
        "utilization_rate": utilization_rate,
        "armed_protection_value": round(armed_protection_value, 2),
        "by_category": {k: {kk: round(vv, 2) for kk, vv in v.items()} for k, v in by_category.items()},
        "top_unclaimed": top_unclaimed,
    }


def quantify_all_members(entitlement_map, current_cycle_label):
    return {mid: quantify_member(mid, recs, current_cycle_label) for mid, recs in entitlement_map.items()}


def portfolio_rollup(all_member_valuations):
    """Aggregate view for the Amex stakeholder-facing 'benefit-program ROI' report."""
    n = len(all_member_valuations)
    if n == 0:
        return {}
    total_unclaimed = sum(v["lifetime_unclaimed"] for v in all_member_valuations.values())
    total_used = sum(v["lifetime_used"] for v in all_member_valuations.values())
    avg_utilization = sum(v["utilization_rate"] or 0 for v in all_member_valuations.values()) / n
    at_risk_members = [
        mid for mid, v in all_member_valuations.items()
        if v["utilization_rate"] is not None and v["utilization_rate"] < 0.4
    ]
    return {
        "member_count": n,
        "portfolio_lifetime_unclaimed": round(total_unclaimed, 2),
        "portfolio_lifetime_used": round(total_used, 2),
        "avg_utilization_rate": round(avg_utilization, 3),
        "at_risk_member_count": len(at_risk_members),
        "at_risk_member_ids": at_risk_members,
    }
