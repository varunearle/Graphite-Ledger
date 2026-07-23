"""
Graphite Ledger — Tests for new features
=============================================
Covers:
  1. Nudge fatigue capping (weekly cap on non-high-urgency nudges)
  2. Digest routing (capped nudges land in the digest, not dropped)
  3. High-urgency nudges always bypass the cap
  4. Nudge effectiveness / conversion tracking
  5. Retention risk scoring (factor breakdown + tiering)
  6. Segment/cohort analytics rollup

Run with: pytest tests/test_new_features.py -v
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from datetime import date
from data_generator import Entitlement, CardMember
from entitlement_engine import map_entitlements_for_member, EntitlementStatus
from valuation_engine import quantify_member
from nudge_engine import NudgeRuleEngine, NudgeFatigueController, Nudge
from effectiveness_engine import compute_nudge_effectiveness
from risk_model import compute_member_risk, compute_trend_factor
from segment_analytics import compute_segment_rollup


TEST_CATALOG = [
    Entitlement("CR-DINING", "credit", "Dining Credit", "desc", 10.00, "monthly", "RESTAURANT"),
    Entitlement("CR-STREAM", "credit", "Streaming Credit", "desc", 12.00, "monthly", "STREAMING"),
    Entitlement("CR-UBER", "credit", "Uber Cash", "desc", 15.00, "monthly", "UBER"),
    Entitlement("CR-AIRLINE", "credit", "Airline Fee Credit", "desc", 200.00, "annual", "AIRLINE_FEE"),
]

RANGE_START = date(2026, 1, 1)
RANGE_END = date(2026, 1, 31)


# ---------------------------------------------------------------------------
# 1-3: Nudge fatigue capping + digest
# ---------------------------------------------------------------------------

def test_low_medium_nudges_capped_at_weekly_limit():
    """Firing 4 medium-urgency nudges for the same member in the same week
    should only let 3 through live (default cap), with the 4th suppressed."""
    fatigue = NudgeFatigueController(weekly_cap=3)
    event_date = date(2026, 1, 5)  # all in the same ISO week
    results = []
    for i in range(4):
        n = Nudge(
            member_id="M-1", txn_id=f"T{i}", trigger="RESTAURANT",
            headline=f"$10 Dining Credit #{i}", body="test", dollar_value=10.0,
            category="credit", urgency="medium",
        )
        results.append(fatigue.gate(n, event_date))

    live = [n for n in results if n.delivery == "live"]
    suppressed = [n for n in results if n.delivery == "suppressed_fatigue"]
    assert len(live) == 3
    assert len(suppressed) == 1


def test_suppressed_nudges_land_in_digest_not_dropped():
    fatigue = NudgeFatigueController(weekly_cap=1)
    event_date = date(2026, 1, 5)
    n1 = Nudge("M-1", "T1", "RESTAURANT", "$10 Dining", "body1", 10.0, "credit", "medium")
    n2 = Nudge("M-1", "T2", "STREAMING", "$12 Streaming", "body2", 12.0, "credit", "medium")
    fatigue.gate(n1, event_date)
    fatigue.gate(n2, event_date)  # this one should be capped

    digest = fatigue.get_current_week_digest("M-1", event_date)
    assert len(digest) == 1
    assert digest[0].txn_id == "T2"


def test_high_urgency_nudges_never_capped():
    """Even after the weekly cap is exhausted by low/medium nudges, a
    high-urgency nudge must still always fire live."""
    fatigue = NudgeFatigueController(weekly_cap=1)
    event_date = date(2026, 1, 5)
    medium = Nudge("M-1", "T1", "RESTAURANT", "$10 Dining", "body", 10.0, "credit", "medium")
    fatigue.gate(medium, event_date)  # uses up the cap of 1

    high1 = Nudge("M-1", "T2", "FLIGHT_PURCHASE", "$200 Airline Credit", "body", 200.0, "credit", "high")
    high2 = Nudge("M-1", "T3", "FLIGHT_PURCHASE", "$200 Airline Credit", "body", 200.0, "credit", "high")
    r1 = fatigue.gate(high1, event_date)
    r2 = fatigue.gate(high2, event_date)
    assert r1.delivery == "live"
    assert r2.delivery == "live"


def test_cap_resets_in_a_new_week():
    fatigue = NudgeFatigueController(weekly_cap=1)
    week1_date = date(2026, 1, 5)
    week2_date = date(2026, 1, 15)  # a different ISO week

    n1 = Nudge("M-1", "T1", "RESTAURANT", "$10 Dining", "body", 10.0, "credit", "medium")
    n2 = Nudge("M-1", "T2", "STREAMING", "$12 Streaming", "body", 12.0, "credit", "medium")
    r1 = fatigue.gate(n1, week1_date)
    r2 = fatigue.gate(n2, week2_date)
    assert r1.delivery == "live"
    assert r2.delivery == "live"  # new week, cap reset, not suppressed


def test_engine_evaluate_transaction_respects_fatigue_controller():
    """Integration: NudgeRuleEngine.evaluate_transaction only returns nudges
    cleared for live delivery when a fatigue controller is attached."""
    fatigue = NudgeFatigueController(weekly_cap=0)  # cap of 0 -> everything non-high is suppressed
    engine = NudgeRuleEngine(TEST_CATALOG, fatigue_controller=fatigue)
    results = map_entitlements_for_member("M-1", [], TEST_CATALOG, RANGE_START, RANGE_END)
    dining_txn = {"txn_id": "T1", "member_id": "M-1", "date": "2026-01-10", "merchant": "CHEZ MARCEL", "category": "RESTAURANT", "amount": 40.0}
    live_nudges = engine.evaluate_transaction(dining_txn, results)
    # Dining nudge is "medium" urgency -> capped at 0 -> should not appear live
    assert live_nudges == []
    # but it should have landed in the digest
    digest = fatigue.get_current_week_digest("M-1", date(2026, 1, 10))
    assert len(digest) == 1


# ---------------------------------------------------------------------------
# 4: Nudge effectiveness
# ---------------------------------------------------------------------------

def test_effectiveness_marks_converted_when_entitlement_was_used():
    entitlement_map = {
        "M-1": [
            EntitlementStatus("CR-DINING", "credit", "Dining Credit", "2026-01", "used", 10.0, use_count=1, evidence_txn_ids=["T1"]),
        ]
    }
    nudge = Nudge("M-1", "T0", "RESTAURANT", "$10 Dining Credit", "body", 10.0, "credit", "medium", delivery="live")
    result = compute_nudge_effectiveness([nudge], entitlement_map)
    assert result["overall_nudged"] == 1
    assert result["overall_converted"] == 1
    assert result["overall_conversion_rate"] == 1.0


def test_effectiveness_marks_not_converted_when_entitlement_stayed_unclaimed():
    entitlement_map = {
        "M-1": [
            EntitlementStatus("CR-DINING", "credit", "Dining Credit", "2026-01", "unclaimed", 10.0),
        ]
    }
    nudge = Nudge("M-1", "T0", "RESTAURANT", "$10 Dining Credit", "body", 10.0, "credit", "medium", delivery="live")
    result = compute_nudge_effectiveness([nudge], entitlement_map)
    assert result["overall_converted"] == 0
    assert result["overall_conversion_rate"] == 0.0


def test_effectiveness_reports_protection_separately():
    nudge = Nudge("M-1", "T0", "FLIGHT_PURCHASE", "$500 Trip Delay", "body", 500.0, "protection", "low", delivery="live")
    result = compute_nudge_effectiveness([nudge], {})
    assert result["protection_acknowledged"] == 1
    assert result["overall_nudged"] == 0  # protection isn't counted toward the claim-conversion rate


# ---------------------------------------------------------------------------
# 5: Retention risk scoring
# ---------------------------------------------------------------------------

def test_risk_score_higher_for_low_utilization_percentile():
    # Same magnitude percentile; only utilization percentile differs.
    low_util_valuation = {"utilization_rate": 0.1, "lifetime_unclaimed": 500.0}
    high_util_valuation = {"utilization_rate": 0.9, "lifetime_unclaimed": 500.0}
    low_risk = compute_member_risk("M-1", [], low_util_valuation, utilization_percentile=0.05, unclaimed_percentile=0.5)
    high_risk = compute_member_risk("M-2", [], high_util_valuation, utilization_percentile=0.95, unclaimed_percentile=0.5)
    assert low_risk["risk_score"] > high_risk["risk_score"]


def test_risk_score_includes_factor_breakdown():
    valuation = {"utilization_rate": 0.5, "lifetime_unclaimed": 100.0}
    risk = compute_member_risk("M-1", [], valuation, utilization_percentile=0.5, unclaimed_percentile=0.5)
    assert "utilization" in risk["factors"]
    assert "trend" in risk["factors"]
    assert "magnitude" in risk["factors"]
    assert risk["risk_tier"] in ("low", "medium", "high", "critical")


def test_percentile_based_risk_avoids_flagging_entire_cohort_when_all_utilization_is_low():
    """The original absolute-threshold approach flagged every member as
    high-risk when the whole cohort's utilization was uniformly low (a
    dataset-wide accounting quirk, not real disengagement). Percentile-based
    scoring should still produce a SPREAD of risk tiers across the cohort
    even when every member's absolute utilization is low."""
    from risk_model import compute_portfolio_risk
    from data_generator import CardMember

    members = [CardMember(f"M-{i}", f"Member {i}", "persona", "2023-01-01", 12) for i in range(10)]
    # All utilization rates are uniformly low (0.05-0.14) -- an absolute
    # threshold of e.g. "<0.4 is at-risk" would flag all 10 as at-risk.
    valuations = {
        m.member_id: {"utilization_rate": 0.05 + i * 0.01, "lifetime_unclaimed": 100.0 + i * 10, "lifetime_used": 10.0}
        for i, m in enumerate(members)
    }
    risk_scores = compute_portfolio_risk(members, {m.member_id: [] for m in members}, valuations)
    tiers = {r["risk_tier"] for r in risk_scores.values()}
    # Percentile ranking guarantees a spread: the best-of-the-worst should
    # not land in the same tier as the worst-of-the-worst.
    assert len(tiers) > 1


def test_trend_factor_detects_rising_unclaimed_value():
    # 4 monthly periods, unclaimed value clearly rising in the second half
    statuses = [
        EntitlementStatus("CR-DINING", "credit", "Dining", "2026-01", "unclaimed", 10.0),
        EntitlementStatus("CR-DINING", "credit", "Dining", "2026-02", "unclaimed", 10.0),
        EntitlementStatus("CR-DINING", "credit", "Dining", "2026-03", "unclaimed", 50.0),
        EntitlementStatus("CR-DINING", "credit", "Dining", "2026-04", "unclaimed", 50.0),
    ]
    trend, early_avg, recent_avg = compute_trend_factor(statuses)
    assert trend > 0  # rising unclaimed value -> positive (worsening) trend
    assert recent_avg > early_avg


def test_trend_factor_neutral_with_insufficient_history():
    statuses = [EntitlementStatus("CR-DINING", "credit", "Dining", "2026-01", "unclaimed", 10.0)]
    trend, early_avg, recent_avg = compute_trend_factor(statuses)
    assert trend == 0.0
    assert early_avg is None


# ---------------------------------------------------------------------------
# 6: Segment analytics
# ---------------------------------------------------------------------------

def test_segment_rollup_groups_by_persona():
    members = [
        CardMember("M-1", "Alice", "dining_enthusiast", "2023-01-01", 12),
        CardMember("M-2", "Bob", "dining_enthusiast", "2023-01-01", 24),
        CardMember("M-3", "Carol", "digital_native", "2023-01-01", 6),
    ]
    valuations = {
        "M-1": {"lifetime_unclaimed": 100.0, "lifetime_used": 50.0, "utilization_rate": 0.33},
        "M-2": {"lifetime_unclaimed": 200.0, "lifetime_used": 50.0, "utilization_rate": 0.2},
        "M-3": {"lifetime_unclaimed": 10.0, "lifetime_used": 90.0, "utilization_rate": 0.9},
    }
    rollup = compute_segment_rollup(members, valuations)
    assert "dining_enthusiast" in rollup
    assert "digital_native" in rollup
    assert rollup["dining_enthusiast"]["member_count"] == 2
    assert rollup["dining_enthusiast"]["avg_lifetime_unclaimed"] == 150.0  # (100+200)/2
    assert rollup["digital_native"]["avg_lifetime_unclaimed"] == 10.0


def test_segment_rollup_sorted_by_unclaimed_value_descending():
    members = [
        CardMember("M-1", "Alice", "low_value_segment", "2023-01-01", 12),
        CardMember("M-2", "Bob", "high_value_segment", "2023-01-01", 12),
    ]
    valuations = {
        "M-1": {"lifetime_unclaimed": 10.0, "lifetime_used": 90.0, "utilization_rate": 0.9},
        "M-2": {"lifetime_unclaimed": 500.0, "lifetime_used": 50.0, "utilization_rate": 0.1},
    }
    rollup = compute_segment_rollup(members, valuations)
    segments_in_order = list(rollup.keys())
    assert segments_in_order[0] == "high_value_segment"


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
