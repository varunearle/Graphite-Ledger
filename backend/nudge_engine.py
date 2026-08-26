"""
Graphite Ledger — Nudge Trigger Engine
==========================================
Task 4 of the brief: fires contextual, moment-of-relevance nudges based on
spend events — e.g. a flight purchase instantly triggers a nudge for an unused
travel credit or lounge pass tied to that trip, rather than a generic monthly
digest.

Trigger model
-------------
Each rule matches an incoming transaction event against conditions, and if
matched, checks whether the member currently has unclaimed value that the
event makes newly relevant. Rules are ordered by specificity/urgency; the
engine returns all matching nudges for a single incoming event (usually 1,
occasionally 2 for a flight purchase that touches credit + lounge + protection
at once).

Nudge fatigue management
-------------------------
Firing a live nudge on every single rule match causes exactly the problem
production nudge/push systems run into: a member with several unclaimed
benefits gets hit with nudge-after-nudge in the same week (dining reminder,
streaming reminder, Uber reminder...) and starts tuning out all of them,
including the ones that matter. Standard fix in fintech/loyalty engagement
platforms (Braze, CleverTap, Capillary) is priority-tiered frequency capping:
high-priority ("act now") nudges always get through uncapped, but low/medium
("worth a look" / "FYI") nudges are capped per member per rolling week — the
overflow isn't dropped, it's batched into a weekly digest so no value is
silently lost, it's just de-prioritized in delivery.

`NudgeFatigueController` implements exactly that: a per-member, per-ISO-week
counter for non-high-urgency nudges, with a configurable cap (default 3/week).
Nudges beyond the cap are marked `suppressed_fatigue` and routed to
`get_digest()` instead of the live feed.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import ClassVar


@dataclass
class Nudge:
    member_id: str
    txn_id: str
    trigger: str
    headline: str
    body: str
    dollar_value: float
    category: str
    urgency: str   # "high" | "medium" | "low"
    delivery: str = "live"   # "live" | "suppressed_fatigue" (routed to digest instead)


def _period_label(d: date) -> str:
    return f"{d.year}-{d.month:02d}"


def _iso_week_label(d: date) -> str:
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


class NudgeFatigueController:
    """
    Caps non-high-urgency nudges per member per rolling ISO week. High-urgency
    ("act now") nudges always pass through live, uncapped — capping only
    applies to the minor/informational tier, matching the standard P0/P1-P2
    split used in production engagement platforms (P0 = transactional/urgent,
    always delivered; P1-P2 = engagement/informational, batched + capped).
    """

    def __init__(self, weekly_cap: int = 3):
        self.weekly_cap = weekly_cap
        self._counts: dict[tuple, int] = defaultdict(int)   # (member_id, week_label) -> count
        self._digest: dict[tuple, list] = defaultdict(list)  # (member_id, week_label) -> [Nudge]

    def gate(self, nudge: Nudge, event_date: date) -> Nudge:
        """Decide whether this nudge fires live or gets routed to the digest.
        Mutates and returns the nudge with its `delivery` field set."""
        if nudge.urgency == "high":
            nudge.delivery = "live"
            return nudge

        week = _iso_week_label(event_date)
        key = (nudge.member_id, week)
        if self._counts[key] < self.weekly_cap:
            self._counts[key] += 1
            nudge.delivery = "live"
        else:
            nudge.delivery = "suppressed_fatigue"
            self._digest[key].append(nudge)
        return nudge

    def get_digest(self, member_id: str, week_label: str) -> list:
        return self._digest.get((member_id, week_label), [])

    def get_current_week_digest(self, member_id: str, as_of: date) -> list:
        return self.get_digest(member_id, _iso_week_label(as_of))

    def live_count_this_week(self, member_id: str, as_of: date) -> int:
        return self._counts.get((member_id, _iso_week_label(as_of)), 0)


URGENCY_LABEL = {"high": "Act now", "medium": "Worth a look", "low": "FYI"}


class NudgeRuleEngine:
    """
    Rules are declarative: (event_category -> [related entitlement_ids]).
    When a transaction in `event_category` arrives, we look at the member's
    current-cycle unclaimed status for each related entitlement and fire a
    nudge for any that are still unclaimed.
    """

    # Shared, read-only across all instances — never mutated after class body
    # executes, so this is safe as a class attribute (see ClassVar below).
    RULES: ClassVar[dict] = {
        "FLIGHT_PURCHASE": [
            ("CR-AIRLINE", "high", "You just booked a flight — you still have an airline fee credit available this year.", "annual"),
            ("LG-CENTURION", "medium", "Heading to the airport? You have complimentary Centurion Lounge access on this itinerary.", "monthly"),
            ("LG-PRIORITY", "medium", "Your Priority Pass lounge access is available for this trip.", "monthly"),
            ("PR-TRIPDELAY", "low", "This trip is automatically covered by Trip Delay Protection — worth knowing before you fly.", "monthly"),
            ("PR-BAGGAGE", "low", "Baggage on this trip is covered by your card's Baggage Insurance.", "monthly"),
        ],
        "PARTNER_HOTEL": [
            ("CR-HOTEL", "high", "You're booking with a partner hotel — your annual property credit hasn't been applied yet.", "annual"),
        ],
        "RESTAURANT": [
            ("CR-DINING", "medium", "You're dining out — you still have dining credit available this month.", "monthly"),
        ],
        "STREAMING": [
            ("CR-STREAM", "medium", "New streaming charge detected — your monthly streaming credit is still unclaimed.", "monthly"),
        ],
        "UBER": [
            ("CR-UBER", "medium", "You took a rideshare trip — your Uber Cash credit for this month hasn't been used yet.", "monthly"),
        ],
        "CAR_RENTAL": [
            ("PR-CARRENTAL", "low", "This rental is covered by your card's Loss/Damage Waiver — decline the rental company's coverage to avoid double-paying.", "monthly"),
        ],
    }

    def __init__(self, entitlement_catalog, fatigue_controller: NudgeFatigueController = None):
        self.catalog_by_id = {e.entitlement_id: e for e in entitlement_catalog}
        # A fatigue controller is optional so existing callers/tests that only
        # care about raw rule-matching (no capping) keep working unchanged.
        self.fatigue = fatigue_controller

    def evaluate_transaction(self, txn, member_entitlement_statuses) -> list[Nudge]:
        """
        txn: dict with member_id, txn_id, date, category, amount
        member_entitlement_statuses: this member's full EntitlementStatus list
          (from entitlement_engine) — used to check current unclaimed state.

        Returns only nudges cleared for LIVE delivery. If a fatigue controller
        is attached, anything capped is routed to that controller's digest
        instead of being dropped or returned here.
        """
        raw = self._match_rules(txn, member_entitlement_statuses)
        if self.fatigue is None:
            return raw
        t_date = date.fromisoformat(txn["date"])
        gated = [self.fatigue.gate(n, t_date) for n in raw]
        return [n for n in gated if n.delivery == "live"]

    def _match_rules(self, txn, member_entitlement_statuses) -> list[Nudge]:
        nudges = []
        rules = self.RULES.get(txn["category"], [])
        if not rules:
            return nudges

        t_date = date.fromisoformat(txn["date"])
        current_period_monthly = _period_label(t_date)
        current_period_annual = str(t_date.year)

        for entitlement_id, urgency, message, freq in rules:
            ent = self.catalog_by_id.get(entitlement_id)
            if ent is None:
                continue

            if ent.category == "protection":
                # Protection is armed BY this very transaction (e.g. this flight
                # purchase is what puts trip-delay/baggage coverage into effect),
                # so it can't be looked up in a map computed before this event
                # arrived. If this txn's category is the trigger_event for the
                # entitlement, the coverage is live right now — surface it.
                if ent.trigger_event == txn["category"]:
                    nudges.append(Nudge(
                        member_id=txn["member_id"], txn_id=txn["txn_id"], trigger=txn["category"],
                        headline=f"${ent.dollar_value:,.0f} {ent.name}", body=message,
                        dollar_value=ent.dollar_value, category=ent.category, urgency=urgency,
                    ))
                continue

            period_needed = current_period_annual if freq == "annual" else current_period_monthly
            match = next(
                (s for s in member_entitlement_statuses
                 if s.entitlement_id == entitlement_id and s.period_label == period_needed),
                None
            )
            if match and match.status == "unclaimed":
                nudges.append(Nudge(
                    member_id=txn["member_id"], txn_id=txn["txn_id"], trigger=txn["category"],
                    headline=f"${ent.dollar_value:,.0f} {ent.name}", body=message,
                    dollar_value=ent.dollar_value, category=ent.category, urgency=urgency,
                ))
        return nudges

    def run_over_stream(self, transactions, entitlement_map):
        """Simulate the engine watching a full transaction stream in order,
        firing nudges the moment a qualifying event occurs — this is what
        Task 5 (testing) validates against expected trigger conditions.
        Returns only LIVE-delivered nudges; anything fatigue-capped lands in
        self.fatigue's digest instead, if a controller is attached."""
        all_nudges = []
        sorted_txns = sorted(transactions, key=lambda t: t["date"])
        for txn in sorted_txns:
            member_statuses = entitlement_map.get(txn["member_id"], [])
            all_nudges.extend(self.evaluate_transaction(txn, member_statuses))
        return all_nudges

