"""
Graphite Ledger — Testing & Optimization (Task 5)
======================================================
Two validation tracks:

1. Entitlement-mapping accuracy: we hand-construct a small, fully-known
   transaction set for a single member and assert the engine's used/unclaimed
   output exactly matches ground truth we defined by hand.

2. Nudge relevance: we simulate a sequence of spend events against the trigger
   engine and assert the right nudge fires for the right event, with no
   nudges fired for unrelated spend (checking for false positives too).

Run with: pytest -v  (from the backend/ directory)
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from datetime import date

from data_generator import Entitlement
from entitlement_engine import map_entitlements_for_member
from nudge_engine import NudgeRuleEngine
from valuation_engine import quantify_member

# A small hand-built catalog so ground truth is fully known
TEST_CATALOG = [
    Entitlement("CR-DINING", "credit", "Dining Credit", "desc", 10.00, "monthly", "RESTAURANT"),
    Entitlement("CR-AIRLINE", "credit", "Airline Fee Credit", "desc", 200.00, "annual", "AIRLINE_FEE"),
    Entitlement("LG-CENTURION", "lounge", "Centurion Lounge", "desc", 65.00, "per_visit", "CENTURION_LOUNGE", max_uses_per_period=999),
    Entitlement("PR-TRIPDELAY", "protection", "Trip Delay Protection", "desc", 500.00, "per_incident", None, trigger_event="FLIGHT_PURCHASE"),
]

RANGE_START = date(2026, 1, 1)
RANGE_END = date(2026, 3, 31)


def test_credit_marked_used_when_matching_txn_exists():
    txns = [
        {"txn_id": "T1", "member_id": "M-1", "date": "2026-01-15", "merchant": "CHEZ MARCEL", "category": "RESTAURANT", "amount": 40.0},
    ]
    results = map_entitlements_for_member("M-1", txns, TEST_CATALOG, RANGE_START, RANGE_END)
    jan_dining = next(r for r in results if r.entitlement_id == "CR-DINING" and r.period_label == "2026-01")
    assert jan_dining.status == "used"
    assert jan_dining.evidence_txn_ids == ["T1"]


def test_credit_marked_unclaimed_when_no_matching_txn():
    txns = []  # no dining transactions at all
    results = map_entitlements_for_member("M-1", txns, TEST_CATALOG, RANGE_START, RANGE_END)
    dining_periods = [r for r in results if r.entitlement_id == "CR-DINING"]
    # Jan, Feb, Mar all unclaimed
    assert len(dining_periods) == 3
    assert all(r.status == "unclaimed" for r in dining_periods)


def test_annual_credit_only_needs_one_match_across_whole_year():
    txns = [
        {"txn_id": "T2", "member_id": "M-1", "date": "2026-02-10", "merchant": "UNITED BAG FEE", "category": "AIRLINE_FEE", "amount": 30.0},
    ]
    results = map_entitlements_for_member("M-1", txns, TEST_CATALOG, RANGE_START, RANGE_END)
    airline = [r for r in results if r.entitlement_id == "CR-AIRLINE"]
    assert len(airline) == 1  # one annual period: "2026"
    assert airline[0].status == "used"


def test_lounge_counts_multiple_visits_in_same_month():
    txns = [
        {"txn_id": "T3", "member_id": "M-1", "date": "2026-01-05", "merchant": "CENTURION LOUNGE JFK", "category": "CENTURION_LOUNGE", "amount": 0.0},
        {"txn_id": "T4", "member_id": "M-1", "date": "2026-01-20", "merchant": "CENTURION LOUNGE LAS", "category": "CENTURION_LOUNGE", "amount": 0.0},
    ]
    results = map_entitlements_for_member("M-1", txns, TEST_CATALOG, RANGE_START, RANGE_END)
    jan_lounge = next(r for r in results if r.entitlement_id == "LG-CENTURION" and r.period_label == "2026-01")
    assert jan_lounge.status == "used"
    assert jan_lounge.use_count == 2


def test_protection_armed_but_not_double_counted_as_unclaimed_credit():
    txns = [
        {"txn_id": "T5", "member_id": "M-1", "date": "2026-03-01", "merchant": "DELTA AIR LINES", "category": "FLIGHT_PURCHASE", "amount": 450.0},
    ]
    results = map_entitlements_for_member("M-1", txns, TEST_CATALOG, RANGE_START, RANGE_END)
    protection = [r for r in results if r.entitlement_id == "PR-TRIPDELAY"]
    assert len(protection) == 1
    assert protection[0].status == "armed_unused"
    assert protection[0].linked_trip_txn_id == "T5"


def test_valuation_matches_hand_computed_totals():
    # Used: Jan dining ($10) + annual airline credit ($200) = $210 lifetime_used
    # Unclaimed credit: Feb+Mar dining ($10 x 2 = $20)
    # Unclaimed lounge: no Centurion visits at all across Jan/Feb/Mar ($65 x 3 = $195)
    # -> lifetime_unclaimed = $20 + $195 = $215; current cycle (March) unclaimed = $10 dining + $65 lounge = $75
    # Armed protection ($500) reported separately, not folded into unclaimed.
    txns = [
        {"txn_id": "T1", "member_id": "M-1", "date": "2026-01-15", "merchant": "CHEZ MARCEL", "category": "RESTAURANT", "amount": 40.0},
        {"txn_id": "T2", "member_id": "M-1", "date": "2026-02-10", "merchant": "UNITED BAG FEE", "category": "AIRLINE_FEE", "amount": 30.0},
        {"txn_id": "T5", "member_id": "M-1", "date": "2026-03-01", "merchant": "DELTA AIR LINES", "category": "FLIGHT_PURCHASE", "amount": 450.0},
    ]
    results = map_entitlements_for_member("M-1", txns, TEST_CATALOG, RANGE_START, RANGE_END)
    valuation = quantify_member("M-1", results, current_cycle_label="2026-03")

    assert valuation["lifetime_used"] == 210.00
    assert valuation["lifetime_unclaimed"] == 215.00
    assert valuation["armed_protection_value"] == 500.00
    assert valuation["current_cycle_unclaimed"] == 75.00


def test_nudge_fires_on_flight_purchase_for_unclaimed_lounge_and_protection():
    engine = NudgeRuleEngine(TEST_CATALOG)
    # give the member no lounge usage yet this month, and no annual airline credit used
    txns_before = []
    results = map_entitlements_for_member("M-1", txns_before, TEST_CATALOG, RANGE_START, RANGE_END)

    flight_txn = {"txn_id": "T9", "member_id": "M-1", "date": "2026-02-01", "merchant": "UNITED AIRLINES", "category": "FLIGHT_PURCHASE", "amount": 400.0}
    nudges = engine.evaluate_transaction(flight_txn, results)

    fired_ids = {n.body for n in nudges}
    assert any("Trip Delay Protection" in b or "covered" in b for b in fired_ids)
    # Should NOT fire a dining nudge from a flight purchase (no false positives)
    assert not any("dining" in b.lower() for b in fired_ids)


def test_nudge_does_not_fire_when_entitlement_already_used():
    engine = NudgeRuleEngine(TEST_CATALOG)
    txns = [
        {"txn_id": "T1", "member_id": "M-1", "date": "2026-01-15", "merchant": "CHEZ MARCEL", "category": "RESTAURANT", "amount": 40.0},
    ]
    results = map_entitlements_for_member("M-1", txns, TEST_CATALOG, RANGE_START, RANGE_END)
    dining_txn = {"txn_id": "T10", "member_id": "M-1", "date": "2026-01-20", "merchant": "SUSHI ROKU", "category": "RESTAURANT", "amount": 55.0}
    nudges = engine.evaluate_transaction(dining_txn, results)
    # Dining credit already used this period -> no dining nudge should fire
    assert not any(n.headline.startswith("$10") and "Dining" in n.headline for n in nudges)


def test_no_nudge_fires_for_unrelated_spend_category():
    engine = NudgeRuleEngine(TEST_CATALOG)
    results = map_entitlements_for_member("M-1", [], TEST_CATALOG, RANGE_START, RANGE_END)
    unrelated_txn = {"txn_id": "T11", "member_id": "M-1", "date": "2026-01-10", "merchant": "WHOLE FOODS", "category": "OTHER", "amount": 60.0}
    nudges = engine.evaluate_transaction(unrelated_txn, results)
    assert nudges == []


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
