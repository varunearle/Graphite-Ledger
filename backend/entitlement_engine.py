"""
Graphite Ledger — Entitlement Mapping Engine
================================================
Task 1 of the brief: maps each card member's transaction history against their
full benefit entitlement set to determine, per billing cycle, which entitlements
were USED and which were UNCLAIMED.

Design notes
------------
- "credit" entitlements reset every period (monthly/annual) and are considered
  USED if a matching-category transaction occurred in that period (Amex applies
  credits automatically at the point of an eligible purchase in production;
  here we simulate that by category match).
- "lounge" entitlements are usage-count based and effectively uncapped per period
  for this catalog (max_uses_per_period=999) — we still record each visit, since
  the interface wants to show "you've used your lounge access N times" as a
  proof point.
- "protection" entitlements are contingent: they are only IN SCOPE once a
  qualifying purchase event occurs (e.g. a flight purchase arms trip-delay and
  baggage protection for that trip). We report these as "armed_unused" coverage
  the member is carrying rather than a lost-forever dollar, since — unlike an
  expired monthly credit — protection value isn't gone, just unclaimed reserve.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Optional
from collections import defaultdict


@dataclass
class EntitlementStatus:
    entitlement_id: str
    category: str
    name: str
    period_label: str          # e.g. "2026-03" or "2026" for annual
    status: str                # "used" | "unclaimed" | "armed_unused"
    dollar_value: float
    use_count: int = 0
    evidence_txn_ids: list = field(default_factory=list)
    linked_trip_txn_id: Optional[str] = None   # for protection tied to a specific purchase


def _period_label(d: date, frequency: str) -> str:
    if frequency == "annual":
        return str(d.year)
    return f"{d.year}-{d.month:02d}"


def _all_periods_in_range(start: date, end: date, frequency: str):
    periods = []
    if frequency == "annual":
        for y in range(start.year, end.year + 1):
            periods.append(str(y))
        return periods
    cur = date(start.year, start.month, 1)
    while cur <= end:
        periods.append(f"{cur.year}-{cur.month:02d}")
        if cur.month == 12:
            cur = date(cur.year + 1, 1, 1)
        else:
            cur = date(cur.year, cur.month + 1, 1)
    return periods


def map_entitlements_for_member(member_id, transactions, catalog, range_start, range_end):
    """
    Returns a list of EntitlementStatus records — one per (entitlement, period)
    the member was eligible for across the analysis window.
    """
    member_txns = [t for t in transactions if t["member_id"] == member_id]
    results = []

    for ent in catalog:
        if ent.category in ("credit", "lounge"):
            periods = _all_periods_in_range(range_start, range_end, ent.frequency if ent.category == "credit" else "monthly")
            matches_by_period = defaultdict(list)
            for t in member_txns:
                t_date = date.fromisoformat(t["date"])
                if ent.merchant_match and t["category"] == ent.merchant_match:
                    matches_by_period[_period_label(t_date, ent.frequency if ent.category == "credit" else "monthly")].append(t)

            for period in periods:
                matched = matches_by_period.get(period, [])
                if matched:
                    use_count = min(len(matched), ent.max_uses_per_period) if ent.category == "lounge" else 1
                    results.append(EntitlementStatus(
                        entitlement_id=ent.entitlement_id, category=ent.category, name=ent.name,
                        period_label=period, status="used", dollar_value=ent.dollar_value,
                        use_count=use_count,
                        evidence_txn_ids=[t["txn_id"] for t in matched],
                    ))
                else:
                    results.append(EntitlementStatus(
                        entitlement_id=ent.entitlement_id, category=ent.category, name=ent.name,
                        period_label=period, status="unclaimed", dollar_value=ent.dollar_value,
                        use_count=0,
                    ))

        elif ent.category == "protection":
            arming_txns = [t for t in member_txns if t["category"] == ent.trigger_event]
            for t in arming_txns:
                t_date = date.fromisoformat(t["date"])
                if not (range_start <= t_date <= range_end):
                    continue
                results.append(EntitlementStatus(
                    entitlement_id=ent.entitlement_id, category=ent.category, name=ent.name,
                    period_label=_period_label(t_date, "monthly"), status="armed_unused",
                    dollar_value=ent.dollar_value, use_count=0,
                    linked_trip_txn_id=t["txn_id"],
                ))

    return results


def map_entitlements_all_members(members, transactions, catalog, range_start, range_end):
    out = {}
    for m in members:
        out[m.member_id] = map_entitlements_for_member(m.member_id, transactions, catalog, range_start, range_end)
    return out
