import React, { useCallback, useEffect, useMemo, useState } from 'react'
import './App.css'

// In local dev, Vite proxies /api -> http://localhost:8000 (see vite.config.js).
// In production (e.g. Vercel/Render), set VITE_API_URL to your deployed
// backend's base URL as an env var.
const API = `${import.meta.env.VITE_API_URL || ''}/api`
const THEME_KEY = 'graphite-ledger-theme'

function fmt(n) {
  return (n ?? 0).toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 0 })
}

// Thin wrapper around fetch that turns a non-2xx response into a thrown
// Error carrying the backend's own detail message (FastAPI's
// HTTPException body is `{"detail": "..."}`) instead of silently returning
// an error-shaped JSON object that downstream code would try to render as
// if it were real data.
async function fetchJson(url, options) {
  const res = await fetch(url, options)
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      if (body?.detail) {
        detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
      }
    } catch {
      // response wasn't JSON — fall back to statusText
    }
    throw new Error(detail || `Request failed (${res.status})`)
  }
  return res.json()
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

function ErrorNote({ message, onRetry }) {
  return (
    <div className="error-note">
      <div className="error-note-text">Couldn't load this — {message}</div>
      {onRetry && <button className="btn-secondary" onClick={onRetry}>Retry</button>}
    </div>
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
  const [error, setError] = useState(null)

  const fire = useCallback(async () => {
    setLoading(true)
    setResult(null)
    setError(null)
    const sim = SIM_CATEGORIES.find(c => c.value === category)
    try {
      const data = await fetchJson(`${API}/simulate-purchase`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          member_id: memberId, category, merchant: sim.merchant,
          amount: category === 'FLIGHT_PURCHASE' ? 412.0 : 45.0,
        }),
      })
      setResult(data)
      if (onFired) onFired()
    } catch (e) {
      setError(e.message)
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
      {error && <div className="sim-error">Couldn't post that transaction — {error}</div>}
      {result && (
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
          {result.updated_lifetime_unclaimed != null && (
            <div className="sim-live-note">
              Dashboard updated live — lifetime unclaimed is now{' '}
              <span className="mono">${fmt(result.updated_lifetime_unclaimed)}</span>.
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
    let cancelled = false
    fetchJson(`${API}/members/${memberId}/digest`)
      .then(d => { if (!cancelled) setDigest(d) })
      .catch(() => { if (!cancelled) setDigest(null) })
    return () => { cancelled = true }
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
  const [error, setError] = useState(null)
  const [retryTick, setRetryTick] = useState(0)

  useEffect(() => {
    let cancelled = false
    fetchJson(`${API}/members/${memberId}/dashboard`)
      .then(d => { if (!cancelled) { setData(d); setError(null) } })
      .catch(e => { if (!cancelled) setError(e.message) })
    return () => { cancelled = true }
  }, [memberId, refreshKey, retryTick])

  if (!data && error) return <ErrorNote message={error} onRetry={() => setRetryTick(t => t + 1)} />
  if (!data) return <div className="loading">Loading ledger…</div>

  return (
    <>
      {error && (
        <div className="stale-banner">Couldn't refresh — showing the last-loaded numbers. {error}</div>
      )}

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
    let cancelled = false
    fetchJson(`${API}/portfolio/nudge-effectiveness`)
      .then(d => { if (!cancelled) setEff(d) })
      .catch(() => { if (!cancelled) setEff(null) })
    return () => { cancelled = true }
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
    let cancelled = false
    fetchJson(`${API}/portfolio/segments`)
      .then(d => { if (!cancelled) setSegments(d) })
      .catch(() => { if (!cancelled) setSegments(null) })
    return () => { cancelled = true }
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

const SORT_COLUMNS = [
  { key: 'name', label: 'Member' },
  { key: 'lifetime_unclaimed', label: 'Unclaimed' },
  { key: 'utilization_rate', label: 'Utilization' },
  { key: 'risk_score', label: 'Risk' },
]

function PortfolioView() {
  const [rollup, setRollup] = useState(null)
  const [members, setMembers] = useState([])
  const [error, setError] = useState(null)
  const [retryTick, setRetryTick] = useState(0)
  const [search, setSearch] = useState('')
  const [sortKey, setSortKey] = useState('lifetime_unclaimed')
  const [sortDir, setSortDir] = useState('desc')

  useEffect(() => {
    let cancelled = false
    Promise.all([
      fetchJson(`${API}/portfolio/rollup`),
      fetchJson(`${API}/portfolio/members`),
    ]).then(([rollupData, list]) => {
      if (cancelled) return
      setRollup(rollupData)
      setMembers(list)
      setError(null)
    }).catch(e => { if (!cancelled) setError(e.message) })
    return () => { cancelled = true }
  }, [retryTick])

  const sorted = useMemo(() => {
    const q = search.trim().toLowerCase()
    const filtered = q
      ? members.filter(m => m.name.toLowerCase().includes(q) || m.persona.replace(/_/g, ' ').toLowerCase().includes(q))
      : members
    const dir = sortDir === 'asc' ? 1 : -1
    return [...filtered].sort((a, b) => {
      if (sortKey === 'name') return dir * a.name.localeCompare(b.name)
      const av = a[sortKey] ?? -Infinity
      const bv = b[sortKey] ?? -Infinity
      return dir * (av - bv)
    })
  }, [members, search, sortKey, sortDir])

  if (error) return <ErrorNote message={error} onRetry={() => setRetryTick(t => t + 1)} />
  if (!rollup) return <div className="loading">Loading portfolio…</div>

  function toggleSort(key) {
    if (key === sortKey) {
      setSortDir(d => (d === 'desc' ? 'asc' : 'desc'))
    } else {
      setSortKey(key)
      setSortDir(key === 'name' ? 'asc' : 'desc')
    }
  }

  const maxVal = Math.max(...sorted.map(m => m.lifetime_unclaimed), 1)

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
        <div className="section-title-row">
          <div className="section-title">Members ranked by unclaimed value</div>
          <div className="portfolio-controls">
            <input
              className="portfolio-search"
              type="search"
              placeholder="Search name or segment…"
              value={search}
              onChange={e => setSearch(e.target.value)}
              aria-label="Search members"
            />
            <a className="btn-secondary" href={`${API}/portfolio/export.csv`}>Download CSV</a>
          </div>
        </div>
        <div className="portfolio-table">
          <div className="portfolio-row portfolio-header">
            {SORT_COLUMNS.map((col, i) => (
              <React.Fragment key={col.key}>
                <button
                  className={`pr-sort${sortKey === col.key ? ' active' : ''}`}
                  onClick={() => toggleSort(col.key)}
                >
                  {col.label}
                  {sortKey === col.key && <span className="pr-sort-arrow">{sortDir === 'desc' ? ' ▼' : ' ▲'}</span>}
                </button>
                {i === 0 && <div className="pr-header-spacer" />}
              </React.Fragment>
            ))}
          </div>
          {sorted.length === 0 ? (
            <div className="sim-empty portfolio-empty">No members match "{search}".</div>
          ) : (
            sorted.map(m => (
              <div className="portfolio-row" key={m.member_id}>
                <div className="pr-name">{m.name}<span className="pr-persona">{m.persona.replace(/_/g, ' ')}</span></div>
                <div className="pr-track">
                  <div className="pr-fill" style={{ width: `${(m.lifetime_unclaimed / maxVal) * 100}%` }} />
                </div>
                <div className="pr-value mono">${fmt(m.lifetime_unclaimed)}</div>
                <div className="pr-util mono">{m.utilization_rate != null ? `${Math.round(m.utilization_rate * 100)}%` : '—'}</div>
                <div className="pr-risk"><RiskBadge tier={m.risk_tier} score={m.risk_score} /></div>
              </div>
            ))
          )}
        </div>
      </section>
    </>
  )
}

class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props)
    this.state = { hasError: false }
  }

  static getDerivedStateFromError() {
    return { hasError: true }
  }

  componentDidCatch(error, info) {
    console.error('Graphite Ledger crashed:', error, info)
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="crash-screen">
          <div className="crash-title">Something went wrong.</div>
          <div className="crash-sub">
            Try reloading — if it keeps happening, the backend API may be unreachable.
          </div>
          <button className="btn-primary" onClick={() => window.location.reload()}>Reload</button>
        </div>
      )
    }
    return this.props.children
  }
}

function useTheme() {
  const [theme, setTheme] = useState(() => {
    try {
      const stored = localStorage.getItem(THEME_KEY)
      if (stored === 'dark' || stored === 'light') return stored
    } catch {
      // storage disabled — fall through to OS preference
    }
    try {
      if (window.matchMedia?.('(prefers-color-scheme: dark)').matches) return 'dark'
    } catch {
      // matchMedia unavailable — default to light
    }
    return 'light'
  })
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme)
    try {
      localStorage.setItem(THEME_KEY, theme)
    } catch {
      // private browsing / storage disabled — theme just won't persist
    }
  }, [theme])
  return [theme, setTheme]
}

function AppShell() {
  const [members, setMembers] = useState([])
  const [selected, setSelected] = useState(null)
  const [view, setView] = useState('member')
  const [refreshKey, setRefreshKey] = useState(0)
  const [error, setError] = useState(null)
  const [theme, setTheme] = useTheme()

  useEffect(() => {
    let cancelled = false
    fetchJson(`${API}/members`)
      .then(list => {
        if (cancelled) return
        setMembers(list)
        if (list.length) setSelected(list[0].member_id)
      })
      .catch(e => { if (!cancelled) setError(e.message) })
    return () => { cancelled = true }
  }, [])

  return (
    <div className="app">
      <header className="masthead">
        <div className="masthead-left">
          <div className="wordmark">Graphite Ledger</div>
          <div className="tagline">Real-time benefit-underutilization analytics</div>
        </div>
        <div className="masthead-right">
          <button
            className="theme-toggle"
            onClick={() => setTheme(t => (t === 'dark' ? 'light' : 'dark'))}
            aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
            title={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
          >
            {theme === 'dark' ? '☀' : '☾'}
          </button>
          <div className="view-toggle">
            <button className={view === 'member' ? 'active' : ''} onClick={() => setView('member')}>Card member</button>
            <button className={view === 'portfolio' ? 'active' : ''} onClick={() => setView('portfolio')}>Amex view</button>
          </div>
          {view === 'member' && members.length > 0 && (
            <select className="member-select" value={selected || ''} onChange={e => setSelected(e.target.value)}>
              {members.map(m => <option key={m.member_id} value={m.member_id}>{m.name}</option>)}
            </select>
          )}
        </div>
      </header>

      <main className="content">
        {error && <ErrorNote message={error} onRetry={() => window.location.reload()} />}
        {!error && view === 'member' && selected && (
          <MemberDashboard memberId={selected} refreshKey={refreshKey} onSimFired={() => setRefreshKey(k => k + 1)} />
        )}
        {!error && view === 'member' && !selected && members.length === 0 && (
          <div className="loading">Loading ledger…</div>
        )}
        {!error && view === 'portfolio' && <PortfolioView />}
      </main>

      <footer className="foot">
        Graphite Ledger · 3 benefit categories, single realistic card member dataset
      </footer>
    </div>
  )
}

export default function App() {
  return (
    <ErrorBoundary>
      <AppShell />
    </ErrorBoundary>
  )
}
