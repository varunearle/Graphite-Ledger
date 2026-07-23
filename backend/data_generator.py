"""
Graphite Ledger — Synthetic Dataset Generator
================================================
Builds a single, realistic card member dataset spanning 3 benefit categories:
  1. Statement credits (recurring, category-locked, e.g. "Uber Cash", "Dining Credit")
  2. Lounge access (usage-count entitlements tied to a network, e.g. Centurion Lounge)
  3. Travel & purchase protection (contingent entitlements triggered by a purchase event)

Output: entitlement_catalog, card_members, transactions — either as in-memory
Python objects (importable) or written to Postgres-compatible CSV/SQL seed files.

This is deliberately deterministic (seeded) so entitlement-mapping accuracy can be
validated against known ground truth in tests/test_engine.py.
"""

import random
import json
import csv
import os
from datetime import date, timedelta, datetime
from dataclasses import dataclass, asdict, field
from typing import Optional

random.seed(42)

OUT_DIR = os.path.join(os.path.dirname(__file__), "seed_data")
os.makedirs(OUT_DIR, exist_ok=True)

# ---------------------------------------------------------------------------
# 1. Entitlement Catalog — the structured "what am I owed" reference table
# ---------------------------------------------------------------------------

@dataclass
class Entitlement:
    entitlement_id: str
    category: str          # "credit" | "lounge" | "protection"
    name: str
    description: str
    dollar_value: float           # face value per use / per period
    frequency: str                 # "monthly" | "annual" | "per_trip" | "per_incident"
    merchant_match: Optional[str]  # substring/category match used to detect redemption
    trigger_event: Optional[str] = None  # for protection: what purchase category arms it
    max_uses_per_period: int = 1


ENTITLEMENT_CATALOG = [
    Entitlement("CR-UBER", "credit", "Uber Cash", "Monthly Uber Cash credit", 15.00, "monthly", "UBER"),
    Entitlement("CR-DINING", "credit", "Dining Credit", "Monthly dining statement credit", 10.00, "monthly", "RESTAURANT"),
    Entitlement("CR-STREAM", "credit", "Streaming Credit", "Monthly streaming statement credit", 12.00, "monthly", "STREAMING"),
    Entitlement("CR-AIRLINE", "credit", "Airline Fee Credit", "Annual airline incidental fee credit", 200.00, "annual", "AIRLINE_FEE", max_uses_per_period=1),
    Entitlement("CR-HOTEL", "credit", "Hotel Credit", "Annual property credit at partner hotels", 100.00, "annual", "PARTNER_HOTEL"),
    Entitlement("LG-CENTURION", "lounge", "Centurion Lounge Access", "Complimentary lounge visits", 65.00, "per_visit", "CENTURION_LOUNGE", max_uses_per_period=999),
    Entitlement("LG-PRIORITY", "lounge", "Priority Pass Visit", "Complimentary Priority Pass network visit", 32.00, "per_visit", "PRIORITY_PASS_LOUNGE", max_uses_per_period=999),
    Entitlement("PR-TRIPDELAY", "protection", "Trip Delay Protection", "Reimbursement for delays on covered trips", 500.00, "per_incident", None, trigger_event="FLIGHT_PURCHASE"),
    Entitlement("PR-BAGGAGE", "protection", "Baggage Insurance", "Coverage for lost/delayed baggage on covered trips", 1250.00, "per_incident", None, trigger_event="FLIGHT_PURCHASE"),
    Entitlement("PR-PURCHASE", "protection", "Purchase Protection", "Coverage for damaged/stolen eligible purchases", 1000.00, "per_incident", None, trigger_event="ELIGIBLE_PURCHASE"),
    Entitlement("PR-CARRENTAL", "protection", "Car Rental Loss/Damage Waiver", "Coverage when rental is paid with the card", 75000.00, "per_incident", None, trigger_event="CAR_RENTAL"),
]

# ---------------------------------------------------------------------------
# 2. Card Members — a mix of personas so behavior varies realistically
# ---------------------------------------------------------------------------

FIRST_NAMES = ["Avery", "Priya", "Marcus", "Elena", "Jordan", "Wei", "Sofia", "Diego", "Nina", "Owen", "Layla", "Theo"]
LAST_NAMES = ["Chen", "Okafor", "Martinez", "Kowalski", "Nair", "Fontaine", "Reyes", "Kim", "Haddad", "Bianchi"]

PERSONAS = [
    # (label, spend_profile weight overrides, engagement)
    ("frequent_flyer", {"FLIGHT_PURCHASE": 0.9, "CENTURION_LOUNGE": 0.7}, "low_engagement"),
    ("dining_enthusiast", {"RESTAURANT": 0.9, "STREAMING": 0.6}, "medium_engagement"),
    ("occasional_traveler", {"FLIGHT_PURCHASE": 0.3, "PARTNER_HOTEL": 0.3}, "low_engagement"),
    ("digital_native", {"STREAMING": 0.9, "UBER": 0.8}, "high_engagement"),
    ("business_traveler", {"FLIGHT_PURCHASE": 0.8, "CAR_RENTAL": 0.5, "AIRLINE_FEE": 0.6}, "medium_engagement"),
]

MERCHANTS = {
    "UBER": ["UBER TRIP", "UBER EATS"],
    "RESTAURANT": ["CHEZ MARCEL", "SUSHI ROKU", "OLIVE & VINE BISTRO"],
    "STREAMING": ["NETFLIX", "SPOTIFY", "DISNEY+"],
    "AIRLINE_FEE": ["DELTA AIRLINES SEAT FEE", "UNITED BAG FEE"],
    "PARTNER_HOTEL": ["FINE HOTELS & RESORTS - THE PENINSULA"],
    "CENTURION_LOUNGE": ["CENTURION LOUNGE JFK", "CENTURION LOUNGE LAS"],
    "PRIORITY_PASS_LOUNGE": ["PRIORITY PASS LOUNGE ORD"],
    "FLIGHT_PURCHASE": ["DELTA AIR LINES", "UNITED AIRLINES", "AMERICAN AIRLINES"],
    "ELIGIBLE_PURCHASE": ["BEST BUY", "APPLE STORE", "REI CO-OP"],
    "CAR_RENTAL": ["HERTZ RENTAL", "AVIS RENTAL"],
    "OTHER": ["WHOLE FOODS MARKET", "SHELL GAS STATION", "AMAZON.COM", "TARGET", "CVS PHARMACY"],
}

NUM_MEMBERS = 25
CYCLE_START = date(2026, 1, 1)
CYCLE_END = date(2026, 6, 30)   # 6 monthly billing cycles for the demo


@dataclass
class CardMember:
    member_id: str
    name: str
    persona: str
    card_anniversary: str
    tenure_months: int


def month_range(start: date, end: date):
    cur = date(start.year, start.month, 1)
    while cur <= end:
        yield cur
        if cur.month == 12:
            cur = date(cur.year + 1, 1, 1)
        else:
            cur = date(cur.year, cur.month + 1, 1)


def gen_members():
    members = []
    for i in range(NUM_MEMBERS):
        persona_label, _, _ = PERSONAS[i % len(PERSONAS)]
        name = f"{random.choice(FIRST_NAMES)} {random.choice(LAST_NAMES)}"
        members.append(CardMember(
            member_id=f"M-{1000+i}",
            name=name,
            persona=persona_label,
            card_anniversary=str(date(2023, random.randint(1, 12), random.randint(1, 28))),
            tenure_months=random.randint(6, 48),
        ))
    return members


def gen_transactions(members):
    """Generate a transaction stream per member across 6 monthly cycles,
    biased by persona so entitlement usage is realistically uneven."""
    persona_weights = {label: weights for label, weights, _ in PERSONAS}
    txns = []
    txn_id = 0

    for member in members:
        weights = persona_weights[member.persona]
        for cycle_month in month_range(CYCLE_START, CYCLE_END):
            # Baseline everyday spend (not tied to entitlements)
            for _ in range(random.randint(6, 14)):
                d = cycle_month + timedelta(days=random.randint(0, 27))
                merchant = random.choice(MERCHANTS["OTHER"])
                txns.append(dict(
                    txn_id=f"T-{txn_id:06d}", member_id=member.member_id,
                    date=str(d), merchant=merchant, category="OTHER",
                    amount=round(random.uniform(8, 120), 2),
                ))
                txn_id += 1

            # Persona-weighted category spend (may or may not trigger entitlement match)
            for category, prob in weights.items():
                if random.random() < prob:
                    d = cycle_month + timedelta(days=random.randint(0, 27))
                    merchant = random.choice(MERCHANTS.get(category, MERCHANTS["OTHER"]))
                    amount = {
                        "FLIGHT_PURCHASE": round(random.uniform(180, 650), 2),
                        "CAR_RENTAL": round(random.uniform(150, 400), 2),
                        "CENTURION_LOUNGE": 0.0,   # complimentary visit, no charge
                        "PRIORITY_PASS_LOUNGE": 0.0,
                        "RESTAURANT": round(random.uniform(25, 90), 2),
                        "STREAMING": round(random.uniform(8, 20), 2),
                        "UBER": round(random.uniform(9, 35), 2),
                        "AIRLINE_FEE": round(random.uniform(25, 60), 2),
                        "PARTNER_HOTEL": round(random.uniform(200, 500), 2),
                    }.get(category, round(random.uniform(20, 100), 2))
                    txns.append(dict(
                        txn_id=f"T-{txn_id:06d}", member_id=member.member_id,
                        date=str(d), merchant=merchant, category=category,
                        amount=amount,
                    ))
                    txn_id += 1
    return txns


def write_seed_files():
    members = gen_members()
    txns = gen_transactions(members)

    with open(os.path.join(OUT_DIR, "entitlement_catalog.json"), "w") as f:
        json.dump([asdict(e) for e in ENTITLEMENT_CATALOG], f, indent=2)

    with open(os.path.join(OUT_DIR, "card_members.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(asdict(members[0]).keys()))
        w.writeheader()
        for m in members:
            w.writerow(asdict(m))

    with open(os.path.join(OUT_DIR, "transactions.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(txns[0].keys()))
        w.writeheader()
        for t in txns:
            w.writerow(t)

    print(f"Wrote {len(members)} members and {len(txns)} transactions to {OUT_DIR}")
    return members, txns


if __name__ == "__main__":
    write_seed_files()
