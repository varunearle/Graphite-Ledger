import React, { useEffect, useState, useCallback } from 'react'
import './App.css'

// In local dev, Vite proxies /api -> http://localhost:8000 (see vite.config.js).
// In production (e.g. Vercel/Render), set VITE_API_URL to your deployed
// backend's base URL as an env var.
const API = `${import.meta.env.VITE_API_URL || ''}/api`

function fmt(n) {
  return (n ?? 0).toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 0 })
}

function CountUp({ value, prefix = '$' }) {
  const [display, setDisplay] = useState(0)
  useEffect(() => {
    let raf
    const start = performance.now()
    const duration = 900
    const from = 0
    const to = value || 0
    function tick(now) {
      const t = Math.min(1, (now - start) / duration)
      const eased = 1 - Math.pow(1 - t, 3)
      setDisplay(from + (to - from) * eased)
      if (t < 1) raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [value])
  return <span className="mono">{prefix}{fmt(display)}</span>
}

const URGENCY_LABEL = { high: 'Act now', medium: 'Worth a look', low: 'FYI' }
const RISK_TIER_LABEL = { low: 'Low risk', medium: 'Medium risk', high: 'High risk', critical: 'Critical risk' }

function RiskBadge({ tier, score }) {
  if (!tier) return null
  return (
    <span className={`risk-badge risk-${tier}`}>
      {RISK_TIER_LABEL[tier]} <span className="mono">{score}</span>
    </span>
  )
}

function NudgeCard({ n }) {
  return (
    <div className={`nudge-card urgency-${n.urgency}`}>
      <div className="nudge-top">
        <span className="nudge-urgency">{URGENCY_LABEL[n.urgency] || n.urgency}</span>
        <span className="nudge-trigger mono">{n.trigger}</span>
      </div>
      <div className="nudge-headline">{n.headline}</div>
      <div className="nudge-body">{n.body}</div>
    </div>
  )
}

function UnclaimedSlip({ item, rank }) {
  return (
    <div className="slip">
      <div className="slip-rank mono">0{rank}</div>
      <div className="slip-body">
        <div className="slip-name">{item.name}</div>
        <div className="slip-meta">
          {item.is_current_cycle ? <span className="badge-cycle">this cycle</span> : <span className="badge-past">{item.period}</span>}
          <span className="slip-category">{item.category}</span>
        </div>
      </div>
      <div className="slip-value mono">${fmt(item.dollar_value)}</div>
    </div>
  )
}

function CategoryBars({ byCategory }) {
  const cats = ['credit', 'lounge', 'protection']
  return (
    <div className="cat-bars">
      {cats.map(cat => {
        const d = byCategory[cat] || {}
        const used = d.used || 0
        const unclaimed = d.unclaimed || 0
        const armed = d.armed_unused || 0
        const total = used + unclaimed + armed || 1
        return (
          <div className="cat-row" key={cat}>
            <div className="cat-label">{cat}</div>
            <div className="cat-track">
              {used > 0 && <div className="cat-seg seg-used" style={{ width: `${(used/total)*100}%` }} />}
              {unclaimed > 0 && <div className="cat-seg seg-unclaimed" style={{ width: `${(unclaimed/total)*100}%` }} />}
              {armed > 0 && <div className="cat-seg seg-armed" style={{ width: `${(armed/total)*100}%` }} />}
            </div>
            <div className="cat-figures mono">
              {used > 0 && <span className="fig-used">${fmt(used)} used</span>}
              {unclaimed > 0 && <span className="fig-unclaimed">${fmt(unclaimed)} unclaimed</span>}
              {armed > 0 && <span className="fig-armed">${fmt(armed)} in reserve</span>}
            </div>
          </div>
        )
      })}
    </div>
  )
}

const SIM_CATEGORIES = [
  { value: 'FLIGHT_PURCHASE', label: 'Book a flight', merchant: 'DELTA AIR LINES' },
  { value: 'RESTAURANT', label: 'Dine out', merchant: 'CHEZ MARCEL' },
  { value: 'STREAMING', label: 'Streaming charge', merchant: 'NETFLIX' },
  { value: 'UBER', label: 'Rideshare trip', merchant: 'UBER TRIP' },
  { value: 'CAR_RENTAL', label: 'Rent a car', merchant: 'HERTZ RENTAL' },
  { value: 'PARTNER_HOTEL', label: 'Book partner hotel', merchant: 'FINE HOTELS & RESORTS' },
]

function Simulator({ memberId, onFired }) {
  const [category, setCategory] = useState(SIM_CATEGORIES[0].value)
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState(null)

  const fire = useCallback(async () => {
    setLoading(true)
    setResult(null)
    const sim = SIM_CATEGORIES.find(c => c.value === category)
    try {
      const res = await fetch(`${API}/simulate-purchase`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          member_id: memberId, category, merchant: sim.merchant,
          amount: category === 'FLIGHT_PURCHASE' ? 412.0 : 45.0,
        }),
      })
      const data = await res.json()
      setResult(data)
      if (onFired) onFired()
    } catch (e) {
      setResult({ error: true })
    } finally {
      setLoading(false)
    }
  }, [category, memberId, onFired])

  return (
    <div className="simulator">
      <div className="sim-label">Live trigger test — post a transaction, watch a nudge fire in real time (subject to the weekly fatigue cap below)</div>
      <div className="sim-row">
        <select value={category} onChange={e => setCategory(e.target.value)}>
          {SIM_CATEGORIES.map(c => <option key={c.value} value={c.value}>{c.label}</option>)}
        </select>
        <button className="btn-primary" onClick={fire} disabled={loading}>
          {loading ? 'Posting…' : 'Post transaction'}
        </button>
      </div>
      {result && !result.error && (
        <div className="sim-result">
          <div className="sim-txn mono">
            {result.transaction.merchant} · ${result.transaction.amount.toFixed(2)}
          </div>
          {result.nudges_fired.length === 0 ? (
            <div className="sim-empty">
              No live nudge fired — every related benefit is already claimed this period, or this member has hit their weekly cap on minor nudges (check the digest).
            </div>
          ) : (
            result.nudges_fired.map((n, i) => (
              <div key={i} className={`sim-nudge urgency-${n.urgency}`}>
                <span className="sim-nudge-dollar mono">${fmt(n.dollar_value)}</span>
                <span>{n.body}</span>
              </div>
            ))
          )}
          {result.weekly_cap != null && (
            <div className="sim-cap-status mono">
              {result.weekly_live_count}/{result.weekly_cap} minor nudges used this week
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function DigestPanel({ memberId, refreshKey }) {
  const [digest, setDigest] = useState(null)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    fetch(`${API}/members/${memberId}/digest`).then(r => r.json()).then(setDigest)
  }, [memberId, refreshKey])

  if (!digest || digest.items.length === 0) return null

  return (
    <div className="digest-panel">
      <button className="digest-toggle" onClick={() => setOpen(o => !o)}>
        <span className="digest-count mono">{digest.items.length}</span>
        <span>minor nudge{digest.items.length !== 1 ? 's' : ''} held back this week — batched here instead of pinging you one at a time</span>
        <span className="digest-caret">{open ? '▲' : '▼'}</span>
      </button>
      {open && (
        <div className="digest-list">
          {digest.items.map((n, i) => (
            <div key={i} className="digest-item">
              <span className="digest-item-dollar mono">${fmt(n.dollar_value)}</span>
              <span>{n.body}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function MemberDashboard({ memberId, refreshKey, onSimFired }) {
  const [data, setData] = useState(null)

  useEffect(() => {
    let cancelled = false
    fetch(`${API}/members/${memberId}/dashboard`).then(r => r.json()).then(d => {
      if (!cancelled) setData(d)
    })
    return () => { cancelled = true }
  }, [memberId, refreshKey])

  if (!data) return <div className="loading">Loading ledger…</div>

  return (
    <>
      <section className="hero">
        <div className="hero-left">
          <div className="eyebrow">Lifetime value left unclaimed</div>
          <div className="hero-number"><CountUp value={data.lifetime_unclaimed} /></div>
          <div className="hero-sub">
            <span className="mono">${fmt(data.current_cycle_unclaimed)}</span> of that is still actionable this cycle
          </div>
        </div>
        <div className="hero-right">
          <div className="stat-block">
            <div className="stat-label">Benefit utilization</div>
            <div className="stat-value mono">
              {data.utilization_rate != null ? `${Math.round(data.utilization_rate * 100)}%` : '—'}
            </div>
          </div>
          <div className="stat-block">
            <div className="stat-label">Protection you're carrying</div>
            <div className="stat-value mono gold">${fmt(data.armed_protection_value)}</div>
          </div>
          <div className="stat-block">
            <div className="stat-label">Retention risk</div>
            <div className="stat-value"><RiskBadge tier={data.risk_tier} score={data.risk_score} /></div>
          </div>
        </div>
      </section>

      <section className="slips-section">
        <div className="section-title">Top unclaimed benefits — in plain terms</div>
        <div className="slips">
          {data.top_unclaimed.map((item, i) => <UnclaimedSlip key={i} item={item} rank={i + 1} />)}
        </div>
      </section>

      <DigestPanel memberId={memberId} refreshKey={refreshKey} />

      <div className="two-col">
        <section className="nudges-section">
          <div className="section-title">Active nudges</div>
          {data.active_nudges.length === 0 ? (
            <div className="sim-empty">No active nudges right now — try the simulator below.</div>
          ) : (
            <div className="nudge-list">
              {data.active_nudges.map((n, i) => <NudgeCard key={i} n={n} />)}
            </div>
          )}
          <Simulator memberId={memberId} onFired={onSimFired} />
        </section>

        <section className="breakdown-section">
          <div className="section-title">By category</div>
          <CategoryBars byCategory={data.by_category} />
        </section>
      </div>
    </>
  )
}

function EffectivenessPanel() {
  const [eff, setEff] = useState(null)
  useEffect(() => {
    fetch(`${API}/portfolio/nudge-effectiveness`).then(r => r.json()).then(setEff)
  }, [])
  if (!eff) return null

  return (
    <section className="effectiveness-section">
      <div className="section-title">Are the nudges actually working?</div>
      <div className="eff-row">
        <div className="eff-stat">
          <div className="stat-label">Overall claim-conversion rate</div>
          <div className="stat-value mono gold">
            {eff.overall_conversion_rate != null ? `${Math.round(eff.overall_conversion_rate * 100)}%` : '—'}
          </div>
          <div className="eff-sub mono">{eff.overall_converted} of {eff.overall_nudged} nudged benefits claimed</div>
        </div>
        <div className="eff-cats">
          {Object.entries(eff.by_category).map(([cat, v]) => (
            <div className="eff-cat-row" key={cat}>
              <span className="eff-cat-label">{cat}</span>
              <span className="eff-cat-value mono">
                {v.conversion_rate != null ? `${Math.round(v.conversion_rate * 100)}%` : '—'} ({v.converted}/{v.nudged})
              </span>
            </div>
          ))}
        </div>
      </div>
      <div className="eff-note">{eff.methodology_note}</div>
    </section>
  )
}

function SegmentPanel() {
  const [segments, setSegments] = useState(null)
  useEffect(() => {
    fetch(`${API}/portfolio/segments`).then(r => r.json()).then(setSegments)
  }, [])
  if (!segments) return null

  return (
    <section className="segment-section">
      <div className="section-title">By member segment</div>
      <div className="segment-table">
        {Object.values(segments).map(seg => (
          <div className="segment-row" key={seg.segment}>
            <div className="seg-name">{seg.segment.replace(/_/g, ' ')}<span className="seg-count mono">{seg.member_count} members</span></div>
            <div className="seg-figure">
              <div className="stat-label">Avg. unclaimed</div>
              <div className="mono">${fmt(seg.avg_lifetime_unclaimed)}</div>
            </div>
            <div className="seg-figure">
              <div className="stat-label">Avg. utilization</div>
              <div className="mono">{seg.avg_utilization_rate != null ? `${Math.round(seg.avg_utilization_rate * 100)}%` : '—'}</div>
            </div>
            <div className="seg-figure">
              <div className="stat-label">Avg. risk score</div>
              <div className="mono">{seg.avg_risk_score ?? '—'}</div>
            </div>
            <div className="seg-figure">
              <div className="stat-label">High/critical risk</div>
              <div className="mono rust">{seg.critical_or_high_risk_count ?? '—'}</div>
            </div>
          </div>
        ))}
      </div>
    </section>
  )
}

function PortfolioView() {
  const [rollup, setRollup] = useState(null)
  const [members, setMembers] = useState([])

  useEffect(() => {
    fetch(`${API}/portfolio/rollup`).then(r => r.json()).then(setRollup)
    fetch(`${API}/portfolio/members`).then(r => r.json()).then(list => {
      setMembers([...list].sort((a, b) => b.lifetime_unclaimed - a.lifetime_unclaimed))
    })
  }, [])

  if (!rollup) return <div className="loading">Loading portfolio…</div>
  const maxVal = Math.max(...members.map(m => m.lifetime_unclaimed), 1)

  return (
    <>
      <section className="hero">
        <div className="hero-left">
          <div className="eyebrow">Portfolio unclaimed value — benefit-program ROI</div>
          <div className="hero-number"><CountUp value={rollup.portfolio_lifetime_unclaimed} /></div>
          <div className="hero-sub">across <span className="mono">{rollup.member_count}</span> card members in this cohort</div>
        </div>
        <div className="hero-right">
          <div className="stat-block">
            <div className="stat-label">Avg. utilization</div>
            <div className="stat-value mono">{Math.round(rollup.avg_utilization_rate * 100)}%</div>
          </div>
          <div className="stat-block">
            <div className="stat-label">Retention-risk members</div>
            <div className="stat-value mono rust">{rollup.at_risk_member_count}</div>
          </div>
        </div>
      </section>

      <EffectivenessPanel />
      <SegmentPanel />

      <section className="slips-section">
        <div className="section-title">Members ranked by unclaimed value</div>
        <div className="portfolio-table">
          {members.map(m => (
            <div className="portfolio-row" key={m.member_id}>
              <div className="pr-name">{m.name}<span className="pr-persona">{m.persona.replace(/_/g, ' ')}</span></div>
              <div className="pr-track">
                <div className="pr-fill" style={{ width: `${(m.lifetime_unclaimed / maxVal) * 100}%` }} />
              </div>
              <div className="pr-value mono">${fmt(m.lifetime_unclaimed)}</div>
              <div className="pr-util mono">{m.utilization_rate != null ? `${Math.round(m.utilization_rate * 100)}%` : '—'}</div>
              <div className="pr-risk"><RiskBadge tier={m.risk_tier} score={m.risk_score} /></div>
            </div>
          ))}
        </div>
      </section>
    </>
  )
}

export default function App() {
  const [members, setMembers] = useState([])
  const [selected, setSelected] = useState(null)
  const [view, setView] = useState('member')
  const [refreshKey, setRefreshKey] = useState(0)

  useEffect(() => {
    fetch(`${API}/members`).then(r => r.json()).then(list => {
      setMembers(list)
      if (list.length) setSelected(list[0].member_id)
    })
  }, [])

  return (
    <div className="app">
      <header className="masthead">
        <div className="masthead-left">
          <div className="wordmark">Graphite Ledger</div>
          <div className="tagline">Real-time benefit-underutilization analytics</div>
        </div>
        <div className="masthead-right">
          <div className="view-toggle">
            <button className={view === 'member' ? 'active' : ''} onClick={() => setView('member')}>Card member</button>
            <button className={view === 'portfolio' ? 'active' : ''} onClick={() => setView('portfolio')}>Amex view</button>
          </div>
          {view === 'member' && (
            <select className="member-select" value={selected || ''} onChange={e => setSelected(e.target.value)}>
              {members.map(m => <option key={m.member_id} value={m.member_id}>{m.name}</option>)}
            </select>
          )}
        </div>
      </header>

      <main className="content">
        {view === 'member' && selected && (
          <MemberDashboard memberId={selected} refreshKey={refreshKey} onSimFired={() => setRefreshKey(k => k + 1)} />
        )}
        {view === 'portfolio' && <PortfolioView />}
      </main>

      <footer className="foot">
        Graphite Ledger · hackathon build · 3 benefit categories, single realistic card member dataset
      </footer>
    </div>
  )
}
