"""
Graphite Ledger — FastAPI Backend
=====================================
Ties together:
  - entitlement_engine   (Task 1: mapping)
  - valuation_engine      (Task 2: dollar quantification)
  - nudge_engine          (Task 4: contextual triggers + fatigue capping)
  - effectiveness_engine  (Feature: nudge conversion tracking)
  - risk_model            (Feature: explainable retention risk scoring)
  - segment_analytics     (Feature: persona-cohort rollup)
Serves the React dashboard (Task 3) and a stakeholder-facing portfolio rollup.

Run:
    pip install -r requirements.txt
    uvicorn main:app --reload --port 8000

Schema note: seed data lives in seed_data/*.csv|json and mirrors the Postgres
/ Snowflake-compatible schema in schema.sql. Swapping the CSV loaders below
for asyncpg/SQLAlchemy calls against that schema is a drop-in change — the
engine functions are storage-agnostic (they operate on plain dicts/dataclasses).
"""

import csv
import io
import json
import os
from datetime import date

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field

from data_generator import CYCLE_END, CYCLE_START, CardMember, Entitlement
from effectiveness_engine import compute_nudge_effectiveness
from entitlement_engine import map_entitlements_all_members, map_entitlements_for_member
from nudge_engine import URGENCY_LABEL, NudgeFatigueController, NudgeRuleEngine
from risk_model import compute_portfolio_risk
from segment_analytics import compute_segment_rollup
from valuation_engine import portfolio_rollup, quantify_all_members, quantify_member

BASE_DIR = os.path.dirname(__file__)
SEED_DIR = os.path.join(BASE_DIR, "seed_data")
CURRENT_CYCLE = f"{CYCLE_END.year}-{CYCLE_END.month:02d}"   # most recent closed cycle = "now"

app = FastAPI(title="Graphite Ledger API", version="0.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Load seed data once at startup
# ---------------------------------------------------------------------------

def load_catalog():
    with open(os.path.join(SEED_DIR, "entitlement_catalog.json")) as f:
        raw = json.load(f)
    return [Entitlement(**r) for r in raw]


def load_members():
    members = []
    with open(os.path.join(SEED_DIR, "card_members.csv")) as f:
        for row in csv.DictReader(f):
            row["tenure_months"] = int(row["tenure_months"])
            members.append(CardMember(**row))
    return members


def load_transactions():
    txns = []
    with open(os.path.join(SEED_DIR, "transactions.csv")) as f:
        for row in csv.DictReader(f):
            row["amount"] = float(row["amount"])
            txns.append(row)
    return txns


CATALOG = load_catalog()
MEMBERS = load_members()
TRANSACTIONS = load_transactions()
MEMBERS_BY_ID = {m.member_id: m for m in MEMBERS}

ENTITLEMENT_MAP = map_entitlements_all_members(MEMBERS, TRANSACTIONS, CATALOG, CYCLE_START, CYCLE_END)
VALUATIONS = quantify_all_members(ENTITLEMENT_MAP, CURRENT_CYCLE)

# Feature: nudge fatigue capping. One shared, stateful controller for the
# life of the process — caps non-high-urgency nudges at 3/member/ISO-week,
# routing overflow into a per-member weekly digest instead of dropping it.
FATIGUE_CONTROLLER = NudgeFatigueController(weekly_cap=3)
NUDGE_ENGINE = NudgeRuleEngine(CATALOG, fatigue_controller=FATIGUE_CONTROLLER)
ALL_NUDGES = NUDGE_ENGINE.run_over_stream(TRANSACTIONS, ENTITLEMENT_MAP)  # only LIVE nudges
NUDGES_BY_MEMBER = {}
for n in ALL_NUDGES:
    NUDGES_BY_MEMBER.setdefault(n.member_id, []).append(n)

# Feature: nudge effectiveness — did fired nudges actually precede a claim?
NUDGE_EFFECTIVENESS = compute_nudge_effectiveness(ALL_NUDGES, ENTITLEMENT_MAP)

# Feature: explainable retention risk scoring (replaces the old single
# utilization-threshold flag with a weighted, factor-broken-down score).
RISK_SCORES = compute_portfolio_risk(MEMBERS, ENTITLEMENT_MAP, VALUATIONS)

# Feature: persona/segment cohort rollup.
SEGMENT_ROLLUP = compute_segment_rollup(MEMBERS, VALUATIONS, RISK_SCORES)


def _dedupe_latest_nudges(nudges):
    """Collapse repeated nudges for the same benefit down to the most recent
    one. A member with several qualifying transactions while one entitlement
    sits unclaimed (e.g. multiple flight purchases in a year the airline fee
    credit never gets used) would otherwise pile up N identical "act now"
    cards on their dashboard instead of one current reminder. Dict insertion
    order keeps first-seen position but `[key] = value` always overwrites
    with the latest value, so this naturally keeps the most recent Nudge
    per (headline, category) out of a chronologically-ordered list."""
    latest_by_key = {}
    for n in nudges:
        latest_by_key[(n.headline, n.category)] = n
    return list(latest_by_key.values())


def _nudge_to_dict(n):
    return {
        "headline": n.headline, "body": n.body, "dollar_value": n.dollar_value,
        "category": n.category, "urgency": n.urgency, "trigger": n.trigger,
        "urgency_label": URGENCY_LABEL.get(n.urgency, n.urgency),
    }


# ---------------------------------------------------------------------------
# Routes — Task 1-5 (original scope)
# ---------------------------------------------------------------------------

@app.get("/api/members")
def list_members():
    return [
        {"member_id": m.member_id, "name": m.name, "persona": m.persona, "tenure_months": m.tenure_months}
        for m in MEMBERS
    ]


@app.get("/api/members/{member_id}/dashboard")
def member_dashboard(member_id: str):
    """Task 3: the single payload the card-member interface renders —
    top-3 unclaimed benefits in plain-language dollar-first terms, plus
    the new risk score and digest summary."""
    if member_id not in MEMBERS_BY_ID:
        raise HTTPException(404, "Member not found")
    valuation = VALUATIONS[member_id]
    member = MEMBERS_BY_ID[member_id]
    recent_nudges = sorted(
        _dedupe_latest_nudges(NUDGES_BY_MEMBER.get(member_id, [])),
        key=lambda n: n.urgency != "high"
    )[:5]

    digest = FATIGUE_CONTROLLER.get_current_week_digest(member_id, CYCLE_END)
    risk = RISK_SCORES.get(member_id)

    return {
        "member": {"member_id": member.member_id, "name": member.name, "tenure_months": member.tenure_months},
        "headline_dollar_value": valuation["lifetime_unclaimed"],
        "current_cycle_unclaimed": valuation["current_cycle_unclaimed"],
        "lifetime_unclaimed": valuation["lifetime_unclaimed"],
        "lifetime_used": valuation["lifetime_used"],
        "utilization_rate": valuation["utilization_rate"],
        "armed_protection_value": valuation["armed_protection_value"],
        "top_unclaimed": valuation["top_unclaimed"],
        "by_category": valuation["by_category"],
        "active_nudges": [_nudge_to_dict(n) for n in recent_nudges],
        "digest_pending_count": len(digest),
        "risk_score": risk["risk_score"] if risk else None,
        "risk_tier": risk["risk_tier"] if risk else None,
    }


@app.get("/api/members/{member_id}/entitlements")
def member_entitlements(member_id: str):
    """Raw entitlement-mapping detail (Task 1 output) — for debugging / audit."""
    if member_id not in MEMBERS_BY_ID:
        raise HTTPException(404, "Member not found")
    return [
        {
            "entitlement_id": r.entitlement_id, "category": r.category, "name": r.name,
            "period": r.period_label, "status": r.status, "dollar_value": r.dollar_value,
            "use_count": r.use_count, "evidence_txn_ids": r.evidence_txn_ids,
        }
        for r in ENTITLEMENT_MAP[member_id]
    ]


@app.get("/api/members/{member_id}/nudges")
def member_nudges(member_id: str):
    if member_id not in MEMBERS_BY_ID:
        raise HTTPException(404, "Member not found")
    return [_nudge_to_dict(n) for n in NUDGES_BY_MEMBER.get(member_id, [])]


class SimulatedPurchase(BaseModel):
    member_id: str
    category: str          # e.g. "FLIGHT_PURCHASE", "RESTAURANT", "STREAMING"
    merchant: str
    amount: float = Field(gt=0, description="Transaction amount in USD; must be positive")
    txn_date: str | None = None


@app.post("/api/simulate-purchase")
def simulate_purchase(purchase: SimulatedPurchase):
    """Live demo hook: POST a purchase event and get back the nudge(s) it fires
    in real time — demonstrates Task 4 and the fatigue cap without waiting
    for a batch cycle. If this member has already hit their weekly cap of
    non-high-urgency nudges, matching low/medium nudges are silently routed
    to the digest instead of returned here (high-urgency always comes through).

    Unlike a purely cosmetic demo hook, the simulated transaction is actually
    appended to the in-memory transaction stream and this member's
    entitlement mapping / valuation are recomputed on the spot — along with
    every cohort-relative figure that could shift as a result (risk
    percentiles, segment rollup, nudge-effectiveness). A follow-up GET to the
    dashboard reflects the purchase everywhere, not just in the nudge feed.
    """
    if purchase.member_id not in MEMBERS_BY_ID:
        raise HTTPException(404, "Member not found")
    if purchase.category not in NudgeRuleEngine.RULES:
        raise HTTPException(
            400,
            f"Unknown category '{purchase.category}'. Must be one of: "
            f"{', '.join(sorted(NudgeRuleEngine.RULES))}",
        )
    if purchase.txn_date is not None:
        try:
            date.fromisoformat(purchase.txn_date)
        except ValueError as e:
            raise HTTPException(400, "txn_date must be an ISO date (YYYY-MM-DD)") from e

    global RISK_SCORES, SEGMENT_ROLLUP, NUDGE_EFFECTIVENESS

    member_id = purchase.member_id
    # txn_id derived from the pre-append length of TRANSACTIONS, which only
    # ever grows — guarantees a fresh id on every call, unlike a naive
    # len()-based id computed against a list that's never appended to.
    txn = {
        "txn_id": f"SIM-{member_id}-{len(TRANSACTIONS)}",
        "member_id": member_id,
        "date": purchase.txn_date or str(CYCLE_END),
        "merchant": purchase.merchant,
        "category": purchase.category,
        "amount": purchase.amount,
    }
    TRANSACTIONS.append(txn)

    member_statuses = ENTITLEMENT_MAP.get(member_id, [])
    live_nudges = NUDGE_ENGINE.evaluate_transaction(txn, member_statuses)
    NUDGES_BY_MEMBER.setdefault(member_id, []).extend(live_nudges)
    ALL_NUDGES.extend(live_nudges)

    # Re-derive this member's mapping/valuation from the updated transaction
    # stream, then the portfolio-wide figures downstream of it. Risk is
    # scored by percentile against the cohort, so one member's change can
    # shift everyone's rank — cheap to redo in full at this dataset size
    # (tens of members, thousands of transactions), so we just do it.
    ENTITLEMENT_MAP[member_id] = map_entitlements_for_member(
        member_id, TRANSACTIONS, CATALOG, CYCLE_START, CYCLE_END
    )
    VALUATIONS[member_id] = quantify_member(member_id, ENTITLEMENT_MAP[member_id], CURRENT_CYCLE)
    RISK_SCORES = compute_portfolio_risk(MEMBERS, ENTITLEMENT_MAP, VALUATIONS)
    SEGMENT_ROLLUP = compute_segment_rollup(MEMBERS, VALUATIONS, RISK_SCORES)
    NUDGE_EFFECTIVENESS = compute_nudge_effectiveness(ALL_NUDGES, ENTITLEMENT_MAP)

    risk = RISK_SCORES.get(member_id)
    return {
        "transaction": txn,
        "nudges_fired": [_nudge_to_dict(n) for n in live_nudges],
        "weekly_live_count": FATIGUE_CONTROLLER.live_count_this_week(
            member_id, date.fromisoformat(txn["date"])
        ),
        "weekly_cap": FATIGUE_CONTROLLER.weekly_cap,
        "updated_lifetime_unclaimed": VALUATIONS[member_id]["lifetime_unclaimed"],
        "updated_risk_score": risk["risk_score"] if risk else None,
        "updated_risk_tier": risk["risk_tier"] if risk else None,
    }


@app.get("/api/portfolio/rollup")
def portfolio():
    """Task 2 (stakeholder-facing): benefit-program ROI reportable metrics."""
    return portfolio_rollup(VALUATIONS)


@app.get("/api/portfolio/members")
def portfolio_members():
    """List all members with their unclaimed value — powers a portfolio table view."""
    return [
        {
            "member_id": mid,
            "name": MEMBERS_BY_ID[mid].name,
            "persona": MEMBERS_BY_ID[mid].persona,
            "lifetime_unclaimed": v["lifetime_unclaimed"],
            "utilization_rate": v["utilization_rate"],
            "risk_score": RISK_SCORES.get(mid, {}).get("risk_score"),
            "risk_tier": RISK_SCORES.get(mid, {}).get("risk_tier"),
        }
        for mid, v in VALUATIONS.items()
    ]


# ---------------------------------------------------------------------------
# Routes — new features
# ---------------------------------------------------------------------------

@app.get("/api/portfolio/export.csv")
def export_portfolio_csv():
    """Feature: stakeholder-ready CSV export — the same member-level figures
    behind the Amex-view table and risk list, in a format a benefits team can
    drop straight into a spreadsheet for the benefit-program ROI report."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "member_id", "name", "persona", "tenure_months",
        "lifetime_unclaimed", "lifetime_used", "utilization_rate",
        "armed_protection_value", "risk_score", "risk_tier",
    ])
    ranked = sorted(VALUATIONS.items(), key=lambda kv: -kv[1]["lifetime_unclaimed"])
    for mid, v in ranked:
        member = MEMBERS_BY_ID[mid]
        risk = RISK_SCORES.get(mid, {})
        writer.writerow([
            mid, member.name, member.persona, member.tenure_months,
            v["lifetime_unclaimed"], v["lifetime_used"], v["utilization_rate"],
            v["armed_protection_value"], risk.get("risk_score"), risk.get("risk_tier"),
        ])
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="graphite-ledger-portfolio-{CURRENT_CYCLE}.csv"'},
    )


@app.get("/api/members/{member_id}/digest")
def member_digest(member_id: str):
    """Feature: nudge fatigue management. Low/medium-urgency nudges beyond
    the weekly cap (default 3) aren't dropped — they land here as a
    batched weekly digest, so a member checking in still sees everything,
    just without the same-week barrage of individual pushes."""
    if member_id not in MEMBERS_BY_ID:
        raise HTTPException(404, "Member not found")
    digest = FATIGUE_CONTROLLER.get_current_week_digest(member_id, CYCLE_END)
    return {
        "week": f"{CYCLE_END.isocalendar()[0]}-W{CYCLE_END.isocalendar()[1]:02d}",
        "weekly_cap": FATIGUE_CONTROLLER.weekly_cap,
        "items": [_nudge_to_dict(n) for n in digest],
    }


@app.get("/api/members/{member_id}/risk")
def member_risk(member_id: str):
    """Feature: explainable retention risk score with a factor breakdown,
    so the number is auditable rather than a black box."""
    if member_id not in MEMBERS_BY_ID:
        raise HTTPException(404, "Member not found")
    if member_id not in RISK_SCORES:
        raise HTTPException(404, "Risk score not available for this member")
    return RISK_SCORES[member_id]


@app.get("/api/portfolio/segments")
def portfolio_segments():
    """Feature: persona-cohort analytics — drills the portfolio rollup down
    by member segment so stakeholders can see whether unclaimed value is
    concentrated in a specific cohort rather than spread evenly."""
    return SEGMENT_ROLLUP


@app.get("/api/portfolio/nudge-effectiveness")
def portfolio_nudge_effectiveness():
    """Feature: did nudges actually work? Conversion-rate metric derived from
    real entitlement-mapping outcomes (see effectiveness_engine.py for the
    methodology and its stated limitation)."""
    return NUDGE_EFFECTIVENESS


@app.get("/api/portfolio/risk")
def portfolio_risk():
    """All members' risk scores, sorted highest-risk first — the working
    list a retention team would actually triage from."""
    return sorted(RISK_SCORES.values(), key=lambda r: -r["risk_score"])


@app.get("/")
def root():
    return {"status": "ok", "service": "Graphite Ledger API", "current_cycle": CURRENT_CYCLE}
