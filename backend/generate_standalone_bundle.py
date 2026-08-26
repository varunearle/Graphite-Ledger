"""
Graphite Ledger — Standalone Demo Bundle Generator
=======================================================
The zero-setup standalone demo (standalone-demo/index.html) runs entirely
client-side against a pre-computed JSON payload, so it needs no backend.
That payload used to be a hand-maintained blob with no documented way to
refresh it — this script generates it instead, reusing main.py's already-
computed engine output directly (the exact same entitlement mapping,
valuation, risk scoring, and nudge-dedupe logic the FastAPI backend
serves), so the standalone demo and the live API can't silently drift
apart.

Writes:
  - standalone_data.json (repo root) — the bundle, kept for reference/diffing
  - standalone-demo/index.html — the same bundle injected into the page's
    <script id="ledger-data"> tag

Run from backend/ after regenerating seed data (if changed):
    python3 generate_standalone_bundle.py
"""

import json
import os
import re

import main

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _entitlement_statuses_for_bundle(member_id):
    return [
        {
            "entitlement_id": r.entitlement_id,
            "category": r.category,
            "name": r.name,
            "period_label": r.period_label,
            "status": r.status,
            "dollar_value": r.dollar_value,
        }
        for r in main.ENTITLEMENT_MAP.get(member_id, [])
    ]


def _catalog_for_bundle():
    return [
        {
            "entitlement_id": e.entitlement_id, "category": e.category, "name": e.name,
            "description": e.description, "dollar_value": e.dollar_value, "frequency": e.frequency,
            "merchant_match": e.merchant_match, "trigger_event": e.trigger_event,
            "max_uses_per_period": e.max_uses_per_period,
        }
        for e in main.CATALOG
    ]


def build_bundle():
    members = []
    for m in main.MEMBERS:
        # Reuse the live dashboard route handler directly so this bundle can
        # never diverge from what GET /api/members/{id}/dashboard returns —
        # only trim the fields the standalone demo derives some other way
        # (member identity from the top-level member dict, digest items from
        # their own key instead of just a count).
        dashboard = main.member_dashboard(m.member_id)
        dashboard = {
            k: v for k, v in dashboard.items()
            if k not in ("member", "headline_dollar_value", "digest_pending_count")
        }
        digest = main.FATIGUE_CONTROLLER.get_current_week_digest(m.member_id, main.CYCLE_END)
        members.append({
            "member_id": m.member_id,
            "name": m.name,
            "persona": m.persona,
            "dashboard": dashboard,
            "entitlement_statuses": _entitlement_statuses_for_bundle(m.member_id),
            "digest": [main._nudge_to_dict(n) for n in digest],
            "risk_detail": main.RISK_SCORES.get(m.member_id),
        })

    return {
        "current_cycle": main.CURRENT_CYCLE,
        "members": members,
        "portfolio": main.portfolio_rollup(main.VALUATIONS),
        "catalog": _catalog_for_bundle(),
        "effectiveness": main.NUDGE_EFFECTIVENESS,
        "segments": main.SEGMENT_ROLLUP,
    }


def write_json_file(bundle):
    path = os.path.join(REPO_ROOT, "standalone_data.json")
    with open(path, "w") as f:
        json.dump(bundle, f)
    return path


def inject_into_html(bundle):
    path = os.path.join(REPO_ROOT, "standalone-demo", "index.html")
    with open(path) as f:
        html = f.read()

    payload = json.dumps(bundle)
    new_html, count = re.subn(
        r'(<script id="ledger-data" type="application/json">)(.*?)(</script>)',
        lambda m: m.group(1) + payload + m.group(3),
        html,
        count=1,
        flags=re.DOTALL,
    )
    if count != 1:
        raise RuntimeError("Could not find the ledger-data <script> tag in standalone-demo/index.html")

    with open(path, "w") as f:
        f.write(new_html)
    return path


if __name__ == "__main__":
    generated = build_bundle()
    json_path = write_json_file(generated)
    html_path = inject_into_html(generated)
    print(f"Wrote {json_path}")
    print(f"Updated {html_path}")
