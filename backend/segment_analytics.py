"""
Graphite Ledger — Cohort / Segment Analytics (Feature: segment reporting)
==============================================================================
A single portfolio-wide "$X unclaimed" number is a good headline but useless
for deciding where to act — it can't tell a benefits team whether the
problem is concentrated in one member segment (e.g. business travelers not
using lounge access enough) or spread evenly. This groups the same
valuation output by persona/segment so stakeholders can compare cohorts
side by side, which is the standard next drill-down any enterprise loyalty
or lifecycle-marketing team asks for after seeing an aggregate figure.
"""

from collections import defaultdict


def compute_segment_rollup(members, valuations, risk_scores=None):
    """
    members: list of CardMember
    valuations: {member_id: valuation dict} from valuation_engine
    risk_scores: optional {member_id: risk dict} from risk_model, to fold
      average risk score into the segment view.
    """
    by_segment = defaultdict(list)
    for m in members:
        by_segment[m.persona].append(m.member_id)

    rollup = {}
    for segment, member_ids in by_segment.items():
        segment_valuations = [valuations[mid] for mid in member_ids]
        n = len(segment_valuations)
        total_unclaimed = sum(v["lifetime_unclaimed"] for v in segment_valuations)
        total_used = sum(v["lifetime_used"] for v in segment_valuations)
        utilization_values = [v["utilization_rate"] for v in segment_valuations if v["utilization_rate"] is not None]
        avg_utilization = sum(utilization_values) / len(utilization_values) if utilization_values else None

        entry = {
            "segment": segment,
            "member_count": n,
            "avg_lifetime_unclaimed": round(total_unclaimed / n, 2) if n else 0,
            "total_lifetime_unclaimed": round(total_unclaimed, 2),
            "total_lifetime_used": round(total_used, 2),
            "avg_utilization_rate": round(avg_utilization, 3) if avg_utilization is not None else None,
        }

        if risk_scores:
            segment_scores = [risk_scores[mid]["risk_score"] for mid in member_ids if mid in risk_scores]
            entry["avg_risk_score"] = round(sum(segment_scores) / len(segment_scores), 1) if segment_scores else None
            entry["critical_or_high_risk_count"] = sum(
                1 for mid in member_ids
                if mid in risk_scores and risk_scores[mid]["risk_tier"] in ("critical", "high")
            )

        rollup[segment] = entry

    # Sort segments by avg unclaimed value descending — the ones needing
    # attention first are the ones stakeholders will look at first.
    return dict(sorted(rollup.items(), key=lambda kv: -kv[1]["avg_lifetime_unclaimed"]))
