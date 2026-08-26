"""
Graphite Ledger — API-level tests
======================================
Covers behavior that only exists at the FastAPI route layer (not the pure
engine functions tested in test_engine.py / test_new_features.py):

  1. /api/simulate-purchase input validation (unknown member, bad category,
     non-positive amount)
  2. /api/simulate-purchase generates a fresh, unique txn_id on every call
     instead of colliding within the same process
  3. /api/simulate-purchase actually recomputes the member's valuation, not
     just the nudge feed — so a follow-up dashboard read reflects it
  4. The dashboard's active-nudge feed dedupes repeated nudges for the same
     still-unclaimed benefit down to the most recent one
  5. /api/portfolio/export.csv shape
  6. /api/portfolio/segments carries total_lifetime_used

Run with: pytest tests/test_api.py -v
"""

import csv
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from fastapi.testclient import TestClient

import main
from nudge_engine import Nudge

client = TestClient(main.app)


# ---------------------------------------------------------------------------
# simulate-purchase validation
# ---------------------------------------------------------------------------

def test_simulate_purchase_unknown_member_returns_404():
    resp = client.post("/api/simulate-purchase", json={
        "member_id": "M-9999", "category": "RESTAURANT", "merchant": "TEST", "amount": 20.0,
    })
    assert resp.status_code == 404


def test_simulate_purchase_unknown_category_returns_400():
    resp = client.post("/api/simulate-purchase", json={
        "member_id": "M-1000", "category": "BOGUS_CATEGORY", "merchant": "TEST", "amount": 20.0,
    })
    assert resp.status_code == 400
    assert "Unknown category" in resp.json()["detail"]


def test_simulate_purchase_non_positive_amount_rejected():
    resp = client.post("/api/simulate-purchase", json={
        "member_id": "M-1000", "category": "RESTAURANT", "merchant": "TEST", "amount": 0,
    })
    assert resp.status_code == 422


def test_simulate_purchase_invalid_txn_date_returns_400():
    resp = client.post("/api/simulate-purchase", json={
        "member_id": "M-1000", "category": "RESTAURANT", "merchant": "TEST", "amount": 20.0,
        "txn_date": "not-a-date",
    })
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# unique txn ids (regression test for the id-collision bug)
# ---------------------------------------------------------------------------

def test_simulate_purchase_generates_unique_txn_ids_across_calls():
    ids = set()
    for _ in range(3):
        resp = client.post("/api/simulate-purchase", json={
            "member_id": "M-1001", "category": "STREAMING", "merchant": "NETFLIX", "amount": 15.0,
        })
        assert resp.status_code == 200
        ids.add(resp.json()["transaction"]["txn_id"])
    assert len(ids) == 3  # every call must mint a distinct id, never reuse one


# ---------------------------------------------------------------------------
# live recompute: a simulated purchase must move the member's own valuation
# ---------------------------------------------------------------------------

def _find_member_with_unclaimed_current_cycle_credit():
    """Search the seeded portfolio for a member with a still-unclaimed credit
    in the current cycle whose redemption category is also a valid nudge
    trigger (excludes CR-AIRLINE, whose redemption category "AIRLINE_FEE"
    is deliberately not a simulator-exposed trigger — the credit is claimed
    by an actual fee charge, not the "book a flight" reminder moment)."""
    catalog_by_id = {c.entitlement_id: c for c in main.CATALOG}
    for member in main.MEMBERS:
        entitlements = client.get(f"/api/members/{member.member_id}/entitlements").json()
        for e in entitlements:
            if e["category"] != "credit" or e["status"] != "unclaimed" or e["period"] != main.CURRENT_CYCLE:
                continue
            trigger_category = catalog_by_id[e["entitlement_id"]].merchant_match
            if trigger_category in main.NudgeRuleEngine.RULES:
                return member.member_id, e, trigger_category
    return None, None, None


def test_simulate_purchase_updates_dashboard_valuation_live():
    member_id, target, trigger_category = _find_member_with_unclaimed_current_cycle_credit()
    assert member_id is not None, "expected at least one member with an unclaimed current-cycle credit"

    before = client.get(f"/api/members/{member_id}/dashboard").json()
    resp = client.post("/api/simulate-purchase", json={
        "member_id": member_id, "category": trigger_category, "merchant": "TEST MERCHANT", "amount": 25.0,
    })
    assert resp.status_code == 200
    body = resp.json()
    after = client.get(f"/api/members/{member_id}/dashboard").json()

    # The targeted credit should have flipped from unclaimed to used, so
    # lifetime_unclaimed drops by exactly its dollar value — not just the
    # nudge feed changing while the headline number stays frozen.
    assert after["lifetime_unclaimed"] == round(before["lifetime_unclaimed"] - target["dollar_value"], 2)
    assert body["updated_lifetime_unclaimed"] == after["lifetime_unclaimed"]


# ---------------------------------------------------------------------------
# active-nudge dedupe
# ---------------------------------------------------------------------------

def test_dedupe_latest_nudges_keeps_one_per_benefit():
    old = Nudge("M-1", "T1", "FLIGHT_PURCHASE", "$200 Airline Fee Credit", "first", 200.0, "credit", "high")
    newer = Nudge("M-1", "T2", "FLIGHT_PURCHASE", "$200 Airline Fee Credit", "second", 200.0, "credit", "high")
    other = Nudge("M-1", "T3", "RESTAURANT", "$10 Dining Credit", "third", 10.0, "credit", "medium")

    deduped = main._dedupe_latest_nudges([old, newer, other])

    assert len(deduped) == 2
    airline = next(n for n in deduped if "Airline" in n.headline)
    assert airline.body == "second"  # most recent occurrence wins, not the first


# ---------------------------------------------------------------------------
# CSV export
# ---------------------------------------------------------------------------

def test_export_portfolio_csv_shape():
    resp = client.get("/api/portfolio/export.csv")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    assert "attachment" in resp.headers["content-disposition"]

    rows = list(csv.reader(io.StringIO(resp.text)))
    header, data_rows = rows[0], rows[1:]
    assert header == [
        "member_id", "name", "persona", "tenure_months",
        "lifetime_unclaimed", "lifetime_used", "utilization_rate",
        "armed_protection_value", "risk_score", "risk_tier",
    ]
    assert len(data_rows) == len(main.MEMBERS)


# ---------------------------------------------------------------------------
# segment rollup carries total_lifetime_used (previously computed, dropped)
# ---------------------------------------------------------------------------

def test_segments_include_total_lifetime_used():
    resp = client.get("/api/portfolio/segments")
    assert resp.status_code == 200
    segments = resp.json()
    assert len(segments) > 0
    for seg in segments.values():
        assert "total_lifetime_used" in seg
        assert seg["total_lifetime_used"] >= 0


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
