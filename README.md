# Graphite Ledger
### Real-Time Benefit-Underutilization Analytics & Nudge Engine

Quantifies, in real dollars, the benefit value each Amex card member is leaving
unclaimed — unused credits, lounge visits, and travel/purchase protection —
and delivers a personalized nudge at the moment that value becomes actionable.

---

## Two ways to see it

**1. Zero-setup demo (open this first):** `standalone-demo/index.html`
Open it directly in any browser. It embeds real, pre-computed output from the
actual Python engine for all 25 synthetic card members — including a fully
working "post a transaction, watch a nudge fire" simulator that runs the same
trigger logic client-side. No install, no server. This is what to pull up if
you're pitching in the next 10 minutes.

**2. Full stack (what you'd actually ship):** `backend/` + `frontend/`
FastAPI backend, React frontend, Postgres/Snowflake-compatible schema. See
**Running it** below.

---

## Architecture — mapped to the 5 required tasks

| # | Task | Where it lives |
|---|------|-----------------|
| 1 | **Entitlement Mapping** | `backend/entitlement_engine.py` — maps each member's transaction stream against the entitlement catalog (`backend/data_generator.py::ENTITLEMENT_CATALOG`), producing a `used` / `unclaimed` / `armed_unused` status per (entitlement, billing period). |
| 2 | **Dollar-Value Quantification** | `backend/valuation_engine.py` — turns mapping output into the "value left on the table" metric per member per cycle, plus a `portfolio_rollup()` for the Amex-stakeholder ROI view. |
| 3 | **Card Member Interface** | `frontend/src/App.jsx` — dashboard surfaces the top-3 unclaimed benefits in plain-language, dollar-first terms (see `/api/members/{id}/dashboard`). |
| 4 | **Nudge Logic** | `backend/nudge_engine.py` — a declarative rule table (`NudgeRuleEngine.RULES`) fires a contextual nudge the instant a qualifying transaction arrives (e.g. a flight purchase instantly nudges the unused airline-fee credit + lounge access + trip protection tied to that trip), rather than a generic monthly digest. |
| 5 | **Testing & Optimization** | `backend/tests/test_engine.py` — 9 tests validating entitlement-mapping accuracy against hand-computed ground truth, and nudge relevance (including checks that nudges do *not* fire for unrelated spend or already-claimed benefits). All 9 currently pass. |

### Data layer
`backend/schema.sql` — Postgres DDL (Snowflake-portable: no JSONB, no
Postgres-only types) for `entitlement_catalog`, `card_members`,
`transactions`, plus a materialized `entitlement_status` table and a
`portfolio_rollup` view. The engine functions in step 1–2 operate on plain
dicts/dataclasses, so swapping the CSV loaders in `main.py` for real
Postgres queries against this schema is a drop-in change, not a rewrite.

### Scope (as proposed)
3 benefit categories — statement credits, lounge access, travel/purchase
protection — on one realistic synthetic dataset: 25 card members across 5
personas (frequent flyer, dining enthusiast, occasional traveler, digital
native, business traveler), 6 monthly billing cycles, ~1,700 transactions.

---

## Beyond the original scope: 5 production-shaped features

A hackathon MVP that fires a nudge on every rule match is a real product
risk — it's exactly the "nudge fatigue" problem production engagement
platforms (Braze, CleverTap, Capillary) exist to solve. These 5 features
were added after a stakeholder review flagged that risk directly, plus
research into how fintech/loyalty platforms handle it in production.

1. **Nudge fatigue capping + weekly digest** (`nudge_engine.py`,
   `NudgeFatigueController`) — the core fix. High-urgency ("act now") nudges
   always fire live, uncapped. Medium/low-urgency nudges are capped at 3 per
   member per rolling week; anything beyond the cap isn't dropped, it's
   routed to that member's weekly digest (`GET /api/members/{id}/digest`) so
   no value is silently lost, it's just batched instead of pinging one at a
   time. This mirrors the standard P0/P1-P2 priority-tiered frequency
   capping pattern used across fintech push-notification systems.

2. **Nudge effectiveness tracking** (`effectiveness_engine.py`) — a
   stakeholder asking "is this actually working, or just generating
   messages?" needs an answer. This checks, for every live-fired nudge,
   whether the targeted benefit was subsequently claimed — a real
   conversion-rate metric derived from the entitlement-mapping ground
   truth, not simulated click data. Reported with its own stated
   methodology limitation (`GET /api/portfolio/nudge-effectiveness`):
   it's a correlational proxy, not a verified causal lift, and a real
   rollout should A/B this against a suppressed control group.

3. **Explainable retention risk scoring** (`risk_model.py`) — replaces the
   original single utilization-threshold flag with a weighted 3-factor
   score (utilization percentile, unclaimed-value trend, unclaimed-value
   percentile), each independently inspectable
   (`GET /api/members/{id}/risk`). Scored relative to the cohort
   (percentile rank) rather than an absolute cutoff — testing surfaced that
   an absolute threshold flagged the *entire* cohort as high-risk once a
   dataset-wide accounting quirk depressed everyone's utilization equally,
   which is useless for triage. Percentile scoring produces a real spread
   (low/medium/high/critical) regardless of that kind of cohort-wide skew.

4. **Persona/segment cohort analytics** (`segment_analytics.py`) — a single
   portfolio-wide dollar figure can't tell a benefits team whether the
   problem is concentrated in one member segment or spread evenly. This
   drills the same valuation output down by persona so segments can be
   compared side by side (`GET /api/portfolio/segments`) — the standard
   next question after any aggregate number.

5. **Live fatigue-cap status in the simulator** — the dashboard's live
   "post a transaction" demo now surfaces the member's weekly nudge count
   against the cap in real time, so the capping behavior (not just the
   trigger logic) is visibly demonstrable, not just true in the backend.

All 5 are covered by `backend/tests/test_new_features.py` (15 tests,
alongside the original 9 in `test_engine.py`). Route-level behavior (below)
adds a further 9 in `test_api.py` — **33 tests total, all passing.**

---

## Hardening pass: bugs fixed, tooling added

A repo audit surfaced a handful of real bugs and gaps beyond the original
scope. Fixed, in order of how visible they were:

1. **Duplicate nudge cards on the dashboard.** A member with several
   qualifying transactions while one entitlement sat unclaimed all cycle
   (e.g. a frequent flyer booking multiple flights while the annual airline
   credit never gets used) piled up one identical "act now" card per
   transaction — up to 5 copies of the same `$200 Airline Fee Credit` card
   in testing. This affected **both** the React dashboard and the
   standalone demo's pre-baked data. Fixed by collapsing the active-nudge
   feed to the most recent nudge per distinct benefit (`main.py`,
   `_dedupe_latest_nudges`).
2. **`simulate-purchase` was cosmetic.** Posting a transaction fired a
   nudge card but never touched the member's actual valuation — the
   transaction wasn't persisted, so a follow-up dashboard read showed the
   exact same numbers, and the generated `txn_id` reused
   `len(TRANSACTIONS)` against a list that never grew, so repeated
   simulated purchases in the same session collided on the same id. Fixed:
   the simulated transaction is now appended to the in-memory stream with a
   guaranteed-unique id, and the member's entitlement mapping, valuation,
   risk score, segment rollup, and nudge-effectiveness figures are all
   recomputed on the spot — a follow-up `GET` reflects the purchase
   everywhere, not just in the nudge feed. Also added input validation
   (category must be a real trigger category, amount must be positive).
3. **`segment_analytics.py` silently dropped a computed figure.** It summed
   each segment's total used value and then never returned it. Now surfaced
   as `total_lifetime_used`.
4. **The standalone demo's data had no documented way to regenerate.** A
   213 KB JSON blob sat at the repo root, hand-copied into
   `standalone-demo/index.html`'s embedded `<script>` tag, with nothing
   tying either to the engine that produced them — so they could silently
   go stale (and had: they still carried the duplicate-nudge bug above).
   `backend/generate_standalone_bundle.py` now builds both directly from
   the same engine output the live API serves.
5. **Unused, heavy dependencies.** `pandas` and `scikit-learn` were listed
   in `requirements-dev.txt` but never imported anywhere — `scikit-learn`
   in particular contradicts `risk_model.py`'s own stated design ("No ML
   library is used deliberately"). Removed.
6. **No lint, no CI, no committed lockfile.** Added `ruff` (backend) and
   `eslint` (frontend, flat config) with both wired into
   `.github/workflows/ci.yml` alongside `pytest` and `vite build`, and
   committed `frontend/package-lock.json` so `npm ci` is reproducible.

Plus a few additions purely for polish: a portfolio CSV export
(`GET /api/portfolio/export.csv`), search + sortable columns on the
Amex-view member table, a persisted light/dark theme toggle, and a React
error boundary with per-panel fetch-error handling so a backend hiccup
degrades gracefully instead of a blank screen.

*Known, deliberately-not-fixed issue:* `npm audit` flags a moderate,
dev-server-only advisory in `esbuild` (bundled by Vite 5). The fix requires
jumping to Vite 7+, which — as of this pass — means Vite's new
Rolldown-based bundler and a different peer-dependency set entirely; that's
a real migration, not a patch bump, so it's left as a follow-up rather than
rushed in here. It does not affect production builds.

---

## Running it

```bash
# Backend
cd backend
pip install -r requirements-dev.txt --break-system-packages   # or use a venv
python3 data_generator.py     # regenerates seed_data/ (already included)
uvicorn main:app --reload --port 8000

# Lint + tests
ruff check .
pytest tests/ -v

# Regenerate the standalone demo's bundled data after any engine/data change
python3 generate_standalone_bundle.py

# Frontend (separate terminal)
cd frontend
npm install
npm run lint
npm run dev                    # http://localhost:5173, proxies /api to :8000
```

CI (`.github/workflows/ci.yml`) runs all of the above — `ruff`, `pytest`,
`eslint`, and `vite build` — on every push and PR to `main`.

## Deploying (GitHub + Vercel, no local server needed)

There are two deploy targets here — pick based on how much time you have.

### Option A — the standalone demo (2 minutes, zero backend)

`standalone-demo/index.html` embeds real computed data and runs the nudge
engine client-side, so it needs no backend at all. This is the fastest way
to get a shareable live link.

```bash
# from the repo root
git init
git add .
git commit -m "Graphite Ledger — hackathon build"
git branch -M main
git remote add origin https://github.com/<you>/graphite-ledger.git
git push -u origin main
```

Then on [vercel.com](https://vercel.com):
1. **Add New Project** → import the GitHub repo.
2. Set **Root Directory** to `standalone-demo`.
3. Framework preset: **Other** (it's a static HTML file — no build command,
   no output directory needed).
4. Deploy. You'll get a URL like `graphite-ledger-demo.vercel.app` in under
   a minute.

### Option B — full stack (backend + React frontend, ~10 minutes)

Vercel treats each folder as its own project, so deploy the backend and
frontend as **two separate Vercel projects** from the same GitHub repo:

**1. Backend (FastAPI as a Python serverless function)**
1. **Add New Project** → import the repo → set **Root Directory** to `backend`.
2. Vercel auto-detects `vercel.json` + `api/index.py` (already included) and
   installs from the trimmed `requirements.txt`.
3. Deploy. Note the resulting URL, e.g. `https://graphite-ledger-api.vercel.app`.
4. Sanity check: visit `https://graphite-ledger-api.vercel.app/api/members` —
   you should get back JSON for the 25 seeded members.

**2. Frontend (Vite/React as a static build)**
1. **Add New Project** → import the same repo → set **Root Directory** to `frontend`.
2. Vercel auto-detects Vite (the included `vercel.json` pins this explicitly).
3. Before deploying, add an environment variable:
   `VITE_API_URL = https://graphite-ledger-api.vercel.app` (your backend URL from step 1, **no trailing slash**).
4. Deploy. Your dashboard is now live and talking to the deployed backend —
   CORS is already open (`allow_origins=["*"]`) so no extra config needed.

Note: the backend is a stateless serverless function — the seed dataset
loads fresh on each cold start (fast, since it's flat CSV/JSON, no DB round
trip), so there's no persistent-state concern for this demo scope. If you
later wire it to real Postgres per `schema.sql`, swap the CSV loaders in
`main.py` for DB calls and point `DATABASE_URL` at a hosted Postgres
instance (Vercel Postgres, Neon, Supabase, etc.).



1. Open the standalone HTML. Land on a member's dashboard — lead with the
   big gold number: lifetime dollars left unclaimed.
2. Point at the "top unclaimed benefits" slips — plain language, dollar
   first, readable in under 5 seconds.
3. Scroll to the simulator. Pick **"Book a flight"** → click **Post
   transaction** → a nudge for the unused airline credit + lounge access
   fires immediately. This is the core differentiator: event-triggered, not
   a monthly digest.
4. Switch to **"Amex view"** — lead with the "are the nudges actually
   working?" conversion-rate panel, then the segment breakdown table, then
   the portfolio member list with its per-member risk badges. Search or
   sort the table, then hit **Download CSV** — this is the artifact that's
   actually reportable to stakeholders as benefit-program ROI, not just a
   number on screen.
5. Go back to a member view and click the simulator on a low-value trigger
   (e.g. "Dine out") 3-4 times in a row — the 4th click gets silently
   routed to that member's digest instead of firing live, demonstrating the
   nudge-fatigue cap end to end.

## Methodology notes (be ready to defend these)

- **Credits** reset each period and are marked `used` if a matching-category
  transaction lands in that period — mirrors how Amex already auto-applies
  many statement credits at the point of an eligible purchase.
- **Lounge access** is uncapped per period in this catalog, so an unvisited
  month is reported as unclaimed visit-value at face rate. This is a
  deliberate simplification for the demo; a production version would weight
  this by travel-adjacent spend in that period rather than a flat monthly rate.
- **Protection** (trip delay, baggage, purchase, rental) is reported
  separately as "coverage you're carrying" (`armed_protection_value`), not
  folded into unclaimed dollars — you can't "spend" insurance you didn't
  need, so treating it identically to an expired monthly credit would
  overstate the headline number and invite pushback.

## Why this wins for Amex

Unclaimed benefit value is a leading indicator of retention risk — members
who don't perceive value from their annual fee are the members most likely
to downgrade. Graphite Ledger turns data Amex already holds (entitlements +
transaction stream) into a measurable, personalized retention lever, with a
dollar-value metric that's directly reportable as benefit-program ROI.

Deploy link :- https://graphite-ledger-3.onrender.com/
