import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import {
  Activity, ArrowDown, ArrowRight, ArrowUpRight, BadgeCheck, Banknote, Bell, Check,
  ChevronDown, CircleAlert, CircleHelp, Clock3, Cloud, Code2, Command, Database,
  ExternalLink, Fingerprint, Gauge, Globe2, History, Layers3, LoaderCircle, LockKeyhole,
  Menu, Radio, RefreshCw, ScanLine, Send, Shield, ShieldAlert, ShieldCheck, Siren,
  Sparkles, WalletCards, X,
} from 'lucide-react'
import { API_BASE_URL, explainConnectionError, postEvent, requestHealth } from './api.js'
const AnalyticsCharts = lazy(() => import('./components/AnalyticsCharts.jsx'))
import ArchitectureDiagram from './components/ArchitectureDiagram.jsx'
import DecisionBadge from './components/DecisionBadge.jsx'
import StatCard from './components/StatCard.jsx'
import TransactionTable from './components/TransactionTable.jsx'
import {
  dhakaInputValue, dhakaTimestamp, newSessionId, parseDhakaInput,
  sessionStartEvent, signalEvent, transferEvent,
} from './scenarios.js'

const demoRows = [
  { id: 'NW-014:006', account: 'A-113', amount: 15000, decision: 'HOLD', reason: 'ACCOUNT_TAKEOVER', timestamp: '23:20:00 BST' },
  { id: 'NW-012:018', account: 'A-220', amount: 4200, decision: 'APPROVE', reason: 'NONE', timestamp: '23:18:42 BST' },
  { id: 'NW-009:041', account: 'A-084', amount: 52000, decision: 'DECLINE', reason: 'ACCOUNT_TAKEOVER', timestamp: '23:17:09 BST' },
  { id: 'NW-006:029', account: 'A-307', amount: 8900, decision: 'APPROVE', reason: 'NONE', timestamp: '23:15:31 BST' },
]
const fraudReasons = new Set(['ACCOUNT_TAKEOVER', 'MULE_ACTIVITY', 'SOCIAL_ENGINEERING_SCAM', 'CARD_TESTING', 'DORMANT_REACTIVATION'])

function money(value) {
  return `৳ ${Number(value || 0).toLocaleString('en-BD')}`
}

function timeLabel(value) {
  if (!value) return '—'
  const match = value.match(/T(\d{2}:\d{2}:\d{2})/)
  return match ? `${match[1]} BST` : value
}

function eventRow(payload, response) {
  const reason = Array.isArray(response.reason_codes) ? response.reason_codes.join(', ') : '—'
  return {
    id: `${payload.session_id}:${String(payload.seq).padStart(3, '0')}`,
    account: payload.account_id || '—',
    amount: payload.amount || 0,
    decision: response.decision || 'ACK',
    reason,
    timestamp: timeLabel(payload.ts),
    payload,
    response,
  }
}

function Field({ label, children, className = '' }) {
  return <label className={`field ${className}`}><span>{label}</span>{children}</label>
}

function SectionTitle({ number, eyebrow, title, copy, id }) {
  return <div className="section-title" id={id}><div className="section-index">{number}</div><div><span className="eyebrow">{eyebrow}</span><h2>{title}</h2><p>{copy}</p></div></div>
}

export default function App() {
  const [health, setHealth] = useState({ status: 'checking', message: '' })
  const [healthBusy, setHealthBusy] = useState(false)
  const [sessionId, setSessionId] = useState(() => newSessionId())
  const [accountId, setAccountId] = useState('A-113')
  const [sequence, setSequence] = useState(2)
  const [sessionReady, setSessionReady] = useState(false)
  const [eventType, setEventType] = useState('TRANSFER')
  const [amount, setAmount] = useState('15000')
  const [counterpartyId, setCounterpartyId] = useState('X-771')
  const [timestamp, setTimestamp] = useState(() => dhakaInputValue())
  const [rail, setRail] = useState('NPSB')
  const [deviceId, setDeviceId] = useState('D-ff02')
  const [geo, setGeo] = useState('Dhaka')
  const [counterpartyBank, setCounterpartyBank] = useState('Eastern Bank')
  const [counterpartyName, setCounterpartyName] = useState('Rakib Traders')
  const [firstSeen, setFirstSeen] = useState('')
  const [cardId, setCardId] = useState('CARD-113')
  const [merchantId, setMerchantId] = useState('M-001')
  const [merchantCategory, setMerchantCategory] = useState('GROCERY')
  const [merchantCountry, setMerchantCountry] = useState('BD')
  const [entryMode, setEntryMode] = useState('ONLINE')
  const [agentId, setAgentId] = useState('AG-001')
  const [billerCategory, setBillerCategory] = useState('UTILITY')
  const [source, setSource] = useState('Acme Corp')
  const [sourceCountry, setSourceCountry] = useState('AE')
  const [simBusy, setSimBusy] = useState(false)
  const [simMessage, setSimMessage] = useState('')
  const [lastResult, setLastResult] = useState(null)
  const [liveRows, setLiveRows] = useState([])
  const [filter, setFilter] = useState('ALL')
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [alertsOpen, setAlertsOpen] = useState(false)

  async function checkHealth() {
    setHealthBusy(true)
    try {
      const body = await requestHealth()
      setHealth({ status: body.status === 'ok' ? 'connected' : 'error', message: '' })
    } catch (error) {
      setHealth({ status: 'disconnected', message: explainConnectionError(error) })
    } finally {
      setHealthBusy(false)
    }
  }

  useEffect(() => {
    checkHealth()
    const timer = window.setInterval(checkHealth, 45_000)
    return () => window.clearInterval(timer)
  }, [])

  const counts = useMemo(() => liveRows.reduce((result, row) => {
    if (row.decision in result) result[row.decision] += 1
    result.total += 1
    if (row.decision === 'DECLINE' && row.response.reason_codes?.some((reason) => fraudReasons.has(reason))) result.saved += Number(row.amount)
    return result
  }, { total: 0, APPROVE: 0, HOLD: 0, DECLINE: 0, saved: 0 }), [liveRows])

  const visibleRows = useMemo(() => filter === 'ALL' ? liveRows : liveRows.filter((row) => row.decision === filter), [filter, liveRows])
  const allActual = counts.total > 0

  async function sendEvent(payload, { silent = false } = {}) {
    const result = await postEvent(payload)
    setLastResult({ payload, status: result.status, body: result.body })
    if (result.status >= 200 && result.status < 300 && result.body?.decision) {
      if (['TRANSFER', 'CARD_TXN', 'MFS_CASHOUT', 'BILL_PAY', 'SALARY_CREDIT', 'REMITTANCE_IN'].includes(payload.type)) {
        setLiveRows((rows) => [eventRow(payload, result.body), ...rows])
      }
      return result
    }
    if (!silent) setSimMessage(`API returned ${result.status}: ${result.body?.error || 'Request rejected'}`)
    return result
  }

  async function initializeSession({ id = sessionId, account = accountId, holdRule = false } = {}) {
    setSimBusy(true)
    setSimMessage('')
    setLastResult(null)
    const startEvent = sessionStartEvent(id, new Date(), holdRule, account)
    try {
      const result = await sendEvent(startEvent)
      if (result.status >= 200 && result.status < 300 && result.body?.decision === 'ACK') {
        setSessionId(id)
        setAccountId(account)
        setSequence(2)
        setSessionReady(true)
        setSimMessage(`Session ready · ${id} · account ${account}`)
        return true
      }
      setSessionReady(false)
      return false
    } catch (error) {
      setSessionReady(false)
      setSimMessage(explainConnectionError(error))
      return false
    } finally {
      setSimBusy(false)
    }
  }

  function buildPayload() {
    const eventTime = parseDhakaInput(timestamp)
    const common = {
      session_id: sessionId,
      seq: Number(sequence),
      type: eventType,
      ts: dhakaTimestamp(eventTime),
      received_at: dhakaTimestamp(new Date()),
      customer: {
        id: 'C-113', segment: 'SALARIED', age_band: '26-35', avg_monthly_out: 30000,
        home_geo: 'Rajshahi', account_age_days: 1460, last_active_days: 1,
      },
      account_id: accountId,
      amount: Number(amount),
    }
    if (eventType === 'TRANSFER') return {
      ...common, rail, device_id: deviceId, geo,
      counterparty: { account_id: counterpartyId, bank: counterpartyBank, name: counterpartyName, first_seen: firstSeen || null },
    }
    if (eventType === 'CARD_TXN') return {
      ...common, card_id: cardId, entry_mode: entryMode,
      merchant: { id: merchantId, category: merchantCategory, country: merchantCountry },
    }
    if (eventType === 'MFS_CASHOUT') return { ...common, agent_id: agentId, geo }
    if (eventType === 'BILL_PAY') return { ...common, biller_category: billerCategory }
    if (eventType === 'SALARY_CREDIT') return { ...common, source }
    return { ...common, source_country: sourceCountry }
  }

  async function runDetection(eventOverride) {
    if (!sessionReady) {
      setSimMessage('Initialize a session before submitting a transaction.')
      return
    }
    setSimBusy(true)
    setSimMessage('')
    try {
      const payload = eventOverride || buildPayload()
      const result = await sendEvent(payload)
      if (result.status >= 200 && result.status < 300 && result.body?.decision) {
        setSequence(payload.seq + 1)
        setTimestamp(dhakaInputValue(new Date(Date.now() + 60_000)))
        setSimMessage(`Event ${payload.seq} processed · response received from ${API_BASE_URL}`)
      }
    } catch (error) {
      setSimMessage(explainConnectionError(error))
    } finally {
      setSimBusy(false)
    }
  }

  async function runPreset(kind) {
    setSimBusy(true)
    setSimMessage('')
    setLastResult(null)
    const id = newSessionId()
    const account = 'A-113'
    const now = new Date()
    let seq = 1
    const events = [sessionStartEvent(id, now, kind === 'hold', account)]
    if (kind === 'decline') events.push(signalEvent(id, ++seq, 'SIM_SWAP', new Date(now.getTime() - 5 * 60_000)))
    if (kind === 'hold') {
      events.push(signalEvent(id, ++seq, 'LOGIN', new Date(now.getTime() - 25 * 60_000)))
      events.push(signalEvent(id, ++seq, 'LOGIN', new Date(now.getTime() - 20 * 60_000)))
      events.push(signalEvent(id, ++seq, 'SIM_SWAP', new Date(now.getTime() - 5 * 60_000)))
    }
    const expectedAmount = kind === 'decline' ? 60000 : 15000
    events.push(transferEvent({ sessionId: id, seq: ++seq, timestamp: now, amount: expectedAmount }))
    try {
      let success = true
      let finalDecision = ''
      for (const payload of events) {
        const result = await sendEvent(payload, { silent: true })
        if (result.status < 200 || result.status >= 300 || !result.body?.decision) {
          success = false
          setSimMessage(`Preset stopped at event ${payload.seq}: API returned ${result.status} (${result.body?.error || 'request rejected'}).`)
          break
        }
        if (payload.type === 'TRANSFER') finalDecision = result.body.decision
      }
      setSessionId(id)
      setAccountId(account)
      setSessionReady(success)
      setSequence(seq + 1)
      setTimestamp(dhakaInputValue(new Date(Date.now() + 60_000)))
      if (success) setSimMessage(`${kind.toUpperCase()} scenario completed · actual API decision: ${finalDecision} · session ${id}`)
    } catch (error) {
      setSessionReady(false)
      setSimMessage(explainConnectionError(error))
    } finally {
      setSimBusy(false)
    }
  }

  const stats = allActual ? [
    ['Decisions this browser session', counts.total, 'Actual responses', 'blue', Activity],
    ['Approved', counts.APPROVE, 'Actual responses', 'green', BadgeCheck],
    ['Held', counts.HOLD, 'Actual responses', 'amber', Clock3],
    ['Declined', counts.DECLINE, 'Actual responses', 'red', ShieldAlert],
  ] : [
    ['Transactions processed', '10,482', 'Illustrative only', 'blue', Activity],
    ['Approved', '9,126', 'Illustrative only', 'green', BadgeCheck],
    ['Held for review', '1,014', 'Illustrative only', 'amber', Clock3],
    ['Declined', '342', 'Illustrative only', 'red', ShieldAlert],
  ]

  const nav = [
    { label: 'Overview', href: '#overview', icon: Gauge },
    { label: 'Simulator', href: '#simulator', icon: ScanLine },
    { label: 'Monitoring', href: '#monitoring', icon: History },
    { label: 'Analytics', href: '#analytics', icon: Activity },
    { label: 'Judge demo', href: '#presentation', icon: Sparkles },
  ]

  return (
    <div className="app-shell">
      <aside className={`sidebar ${mobileNavOpen ? 'sidebar-open' : ''}`}>
        <div className="brand"><div className="brand-mark"><Shield size={22} strokeWidth={2} /><span /></div><div className="brand-copy"><strong>NIGHT<span>WATCH</span></strong><small>RISK OPERATIONS</small></div><button className="icon-button mobile-close" onClick={() => setMobileNavOpen(false)} aria-label="Close navigation"><X size={18} /></button></div>
        <div className="workspace-switch"><div className="workspace-avatar">NW</div><div><strong>National Bank</strong><small>Operations workspace</small></div><ChevronDown size={14} /></div>
        <div className="nav-caption">WORKSPACE</div>
        <nav className="main-nav">{nav.map(({ label, href, icon: Icon }, index) => <a key={href} className={index === 0 ? 'nav-active' : ''} href={href} onClick={() => setMobileNavOpen(false)}><Icon size={17} strokeWidth={1.8} /><span>{label}</span>{label === 'Simulator' && <span className="nav-live-dot" />}</a>)}</nav>
        <div className="sidebar-bottom">
          <div className="region-card"><div className="region-top"><Globe2 size={15} /><span>REGION</span><span className="region-live">LIVE</span></div><strong>Dhaka, Bangladesh</strong><small>UTC +06:00 · BDT</small></div>
          <a className="sidebar-link" href={`${API_BASE_URL}/docs`} target="_blank" rel="noreferrer"><Code2 size={16} />API documentation<ExternalLink size={13} /></a>
          <div className="profile-row"><div className="profile-avatar">AR</div><div><strong>Analyst Room</strong><small>Demo workspace</small></div><CircleHelp size={17} className="profile-help" /></div>
        </div>
      </aside>
      {mobileNavOpen && <button className="mobile-scrim" onClick={() => setMobileNavOpen(false)} aria-label="Close menu" />}

      <main className="main-area">
        <header className="topbar">
          <button className="icon-button mobile-menu" onClick={() => setMobileNavOpen(true)} aria-label="Open navigation"><Menu size={19} /></button>
          <div className="breadcrumb"><span>Workspace</span><span>/</span><strong>Overview</strong></div>
          <div className="topbar-right"><span className="date-stamp"><Clock3 size={14} /> DHAKA / BDT</span><div className="notification-wrap"><button className="icon-button notification-button" onClick={() => setAlertsOpen((open) => !open)} aria-label="API alerts information"><Bell size={17} /></button>{alertsOpen && <div className="notification-popover"><strong>No alert feed available</strong><span>The backend currently exposes health and decision endpoints only.</span></div>}</div><div className={`connection-pill ${health.status}`}><span className="connection-dot" />{health.status === 'connected' ? 'API connected' : health.status === 'checking' ? 'Checking API' : 'API disconnected'}</div></div>
        </header>

        <div className="page-content">
          {health.status === 'disconnected' && <div className="connection-alert"><CircleAlert size={18} /><div><strong>Backend connection unavailable</strong><span>{health.message}</span></div><button onClick={checkHealth} disabled={healthBusy}>{healthBusy ? <LoaderCircle className="spin" size={15} /> : <RefreshCw size={15} />}Retry</button></div>}
          <section className="hero-row" id="overview">
            <div><div className="overline"><span className="overline-line" /> FRAUD INTELLIGENCE / LIVE SYSTEM</div><h1>Good evening, <em>Analyst.</em></h1><p>Real-time visibility into transaction risk and decision flow.</p></div>
            <div className="hero-actions"><div className="health-summary"><div className={`health-symbol ${health.status}`}><Activity size={17} /></div><div><small>SYSTEM HEALTH</small><strong>{health.status === 'connected' ? 'Operational' : health.status === 'checking' ? 'Verifying' : 'Unavailable'}</strong></div><button className="health-refresh" onClick={checkHealth} disabled={healthBusy} title="Retry API health check" aria-label="Retry API health check">{healthBusy ? <LoaderCircle className="spin" size={15} /> : <RefreshCw size={15} />}</button></div></div>
          </section>

          <section className="stats-grid" aria-label="Transaction summary">{stats.map(([label, value, note, tone, icon]) => <StatCard key={label} label={label} value={value} note={note} tone={tone} icon={icon} tag={allActual ? 'LIVE' : 'DEMO'} />)}</section>
          <div className="stats-disclaimer"><span className={allActual ? 'source-live-dot' : 'source-demo-dot'} />{allActual ? 'Counts reflect successful /decide responses received in this browser session only. The backend does not expose aggregate history.' : 'Presentation figures are illustrative demo data, not results from the backend.'}<span className="saved-inline"><LockKeyhole size={13} />{allActual ? `${money(counts.saved)} protected by fraud-rule declines` : '৳ 2,840,000 illustrative protected amount'}</span></div>

          <section className="workbench-grid" id="simulator">
            <div className="panel simulator-panel">
              <div className="panel-heading"><div><span className="eyebrow">LIVE TRANSACTION TEST</span><h2>Decision simulator</h2></div><span className="secure-label"><span /> REAL API</span></div>
              <div className="session-controls">
                <Field label="SESSION ID"><input value={sessionId} onChange={(event) => { setSessionId(event.target.value); setSessionReady(false) }} /></Field>
                <Field label="ACCOUNT ID"><input value={accountId} onChange={(event) => { setAccountId(event.target.value); setSessionId(newSessionId()); setSequence(2); setSessionReady(false) }} /></Field>
                <button className={`session-button ${sessionReady ? 'session-ready' : ''}`} onClick={() => initializeSession()} disabled={simBusy || !sessionId || !accountId}>{simBusy ? <LoaderCircle className="spin" size={15} /> : sessionReady ? <Check size={15} /> : <Database size={15} />}{sessionReady ? 'Session ready' : 'Initialize session'}</button>
              </div>
              <div className="form-rule" />
              <div className="form-grid">
                <Field label="SEQUENCE NUMBER"><input type="number" min="1" step="1" value={sequence} onChange={(event) => setSequence(event.target.value)} /></Field>
                <Field label="TRANSACTION TYPE"><select value={eventType} onChange={(event) => setEventType(event.target.value)}><option value="TRANSFER">TRANSFER</option><option value="CARD_TXN">CARD_TXN</option><option value="MFS_CASHOUT">MFS_CASHOUT</option><option value="BILL_PAY">BILL_PAY</option><option value="SALARY_CREDIT">SALARY_CREDIT</option><option value="REMITTANCE_IN">REMITTANCE_IN</option></select></Field>
                <Field label="AMOUNT · BDT"><div className="input-prefix"><span>৳</span><input type="number" min="1" step="1" value={amount} onChange={(event) => setAmount(event.target.value)} /></div></Field>
                <Field label="TIMESTAMP · DHAKA"><input type="datetime-local" value={timestamp} onChange={(event) => setTimestamp(event.target.value)} /></Field>
              </div>
              <div className="additional-heading"><span>EVENT DATA</span><small>Fields follow the selected backend event schema</small></div>
              {eventType === 'TRANSFER' && <div className="form-grid additional-grid">
                <Field label="COUNTERPARTY ID"><input value={counterpartyId} onChange={(event) => setCounterpartyId(event.target.value)} /></Field>
                <Field label="RAIL"><select value={rail} onChange={(event) => setRail(event.target.value)}><option>NPSB</option><option>BEFTN</option><option>RTGS</option><option>INTERNAL</option></select></Field>
                <Field label="COUNTERPARTY BANK"><input value={counterpartyBank} onChange={(event) => setCounterpartyBank(event.target.value)} /></Field>
                <Field label="COUNTERPARTY NAME"><input value={counterpartyName} onChange={(event) => setCounterpartyName(event.target.value)} /></Field>
                <Field label="DEVICE ID"><input value={deviceId} onChange={(event) => setDeviceId(event.target.value)} /></Field>
                <Field label="GEOLOCATION"><input value={geo} onChange={(event) => setGeo(event.target.value)} /></Field>
                <Field label="PAYEE FIRST SEEN · OPTIONAL"><input type="date" value={firstSeen} onChange={(event) => setFirstSeen(event.target.value)} /></Field>
              </div>}
              {eventType === 'CARD_TXN' && <div className="form-grid additional-grid"><Field label="CARD ID"><input value={cardId} onChange={(event) => setCardId(event.target.value)} /></Field><Field label="ENTRY MODE"><select value={entryMode} onChange={(event) => setEntryMode(event.target.value)}><option>ONLINE</option><option>POS</option></select></Field><Field label="MERCHANT ID"><input value={merchantId} onChange={(event) => setMerchantId(event.target.value)} /></Field><Field label="MERCHANT CATEGORY"><input value={merchantCategory} onChange={(event) => setMerchantCategory(event.target.value)} /></Field><Field label="MERCHANT COUNTRY"><input value={merchantCountry} onChange={(event) => setMerchantCountry(event.target.value)} /></Field></div>}
              {eventType === 'MFS_CASHOUT' && <div className="form-grid additional-grid"><Field label="AGENT ID"><input value={agentId} onChange={(event) => setAgentId(event.target.value)} /></Field><Field label="GEOLOCATION"><input value={geo} onChange={(event) => setGeo(event.target.value)} /></Field></div>}
              {eventType === 'BILL_PAY' && <div className="form-grid additional-grid"><Field label="BILLER CATEGORY"><input value={billerCategory} onChange={(event) => setBillerCategory(event.target.value)} /></Field></div>}
              {eventType === 'SALARY_CREDIT' && <div className="form-grid additional-grid"><Field label="SOURCE"><input value={source} onChange={(event) => setSource(event.target.value)} /></Field></div>}
              {eventType === 'REMITTANCE_IN' && <div className="form-grid additional-grid"><Field label="SOURCE COUNTRY"><input value={sourceCountry} onChange={(event) => setSourceCountry(event.target.value)} /></Field></div>}
              <div className="customer-profile-note"><Fingerprint size={13} /><span>Customer profile sent with this event: Night 0 demo fixture <strong>C-113</strong> · SALARIED · Rajshahi.</span></div>
              <div className="simulator-footer"><div className="simulator-hint"><Fingerprint size={15} /><span>Session state is in-memory on the API. A new session starts with the Night 0 ruleset.</span></div><button className="primary-button" onClick={() => runDetection()} disabled={simBusy || !sessionReady || !Number.isInteger(Number(sequence)) || Number(sequence) < 1 || !Number.isInteger(Number(amount)) || Number(amount) <= 0}>{simBusy ? <LoaderCircle className="spin" size={16} /> : <ScanLine size={16} />}{simBusy ? 'Processing...' : 'Run fraud detection'}<ArrowRight size={15} /></button></div>
              {simMessage && <div className={`sim-message ${simMessage.includes('API returned') || simMessage.includes('could not') ? 'sim-message-error' : ''}`} role="status">{simMessage}</div>}
            </div>

            <aside className="panel response-panel">
              <div className="panel-heading response-heading"><div><span className="eyebrow">DECISION OUTPUT</span><h2>API response</h2></div><span className="response-code">JSON</span></div>
              {lastResult ? <>
                <div className={`result-decision result-${String(lastResult.body?.decision || 'error').toLowerCase()}`}>
                  <small>{lastResult.status >= 200 && lastResult.status < 300 ? 'BACKEND DECISION' : `HTTP ${lastResult.status}`}</small>
                  {lastResult.body?.decision ? <div className="result-decision-main"><DecisionBadge decision={lastResult.body.decision} /></div> : <strong>{lastResult.body?.error || 'Request failed'}</strong>}
                  {lastResult.body?.reason_codes?.length > 0 && <div className="reason-chips">{lastResult.body.reason_codes.map((reason) => <span key={reason}>{reason}</span>)}</div>}
                </div>
                <div className="response-fields">{lastResult.body?.matched_rules && <div><span>MATCHED RULES</span><strong>{lastResult.body.matched_rules.length ? lastResult.body.matched_rules.join(', ') : 'None'}</strong></div>}{lastResult.body?.balance_after !== undefined && <div><span>BALANCE AFTER</span><strong>{money(lastResult.body.balance_after)}</strong></div>}{lastResult.body?.actions?.length > 0 && <div><span>ACTIONS</span><strong>{lastResult.body.actions.map((action) => `${action.type} · ${action.account_id}`).join(', ')}</strong></div>}{lastResult.body?.explanation && <div className="response-explanation"><span>EXPLANATION</span><p>{lastResult.body.explanation}</p></div>}</div>
                <details className="raw-response"><summary><Code2 size={14} />Request + raw response<ChevronDown size={13} /></summary><pre>{JSON.stringify({ request: lastResult.payload, status: lastResult.status, response: lastResult.body }, null, 2)}</pre></details>
              </> : <div className="response-empty"><div className="response-orbit"><div><Radio size={24} /></div><span /><span /></div><strong>Awaiting an event</strong><p>Initialize a session, then send a valid event to view the backend decision and response fields.</p><div className="response-empty-line"><i />CONNECTED TO {API_BASE_URL.replace('https://', '').toUpperCase()}</div></div>}
              <div className="response-foot"><span>ACTUAL API RESPONSE</span><span className="response-foot-dot" /></div>
            </aside>
          </section>

          <section className="monitoring-section"><SectionTitle number="01" eyebrow="EVENT STREAM" title="Transaction monitoring" copy="Decisions captured from this browser's successful API calls." /><TransactionTable rows={visibleRows} filter={filter} onFilterChange={setFilter} /></section>

          <section className="analytics-section" id="analytics"><SectionTitle number="02" eyebrow="RISK SIGNALS" title="Fraud analytics" copy="Live visualizations use only decisions returned in this session. Empty-state charts are marked as illustrative." /><Suspense fallback={<div className="analytics-loading"><LoaderCircle className="spin" size={17} />Loading visualizations</div>}><AnalyticsCharts allActual={allActual} counts={counts} liveRows={liveRows} /></Suspense></section>

          <section className="presentation-section" id="presentation"><SectionTitle number="03" eyebrow="PRESENTATION MODE" title="Show the decision path" copy="Run reproducible scenarios against the deployed engine. Each control sends real events and displays the actual response." /><div className="presentation-grid"><div className="panel scenario-panel"><div className="panel-heading"><div><span className="eyebrow">NIGHT 0 · VERIFIED RULESET</span><h3>Judge scenarios</h3></div><span className="scenario-verified"><Check size={13} />API-DRIVEN</span></div><p className="scenario-intro">The rules below are the checked-in Night 0 rules. Outcomes depend on the live backend response, account state, and rule compilation.</p><div className="scenario-list">
              <button className="scenario-item" onClick={() => runPreset('approve')} disabled={simBusy}><span className="scenario-icon approve-icon"><Check size={16} /></span><span className="scenario-copy"><strong>Clean transfer</strong><small>NPSB · ৳15,000 · no recent SIM swap</small></span><DecisionBadge decision="APPROVE" /><ArrowRight size={15} className="scenario-arrow" /></button>
              <button className="scenario-item" onClick={() => runPreset('hold')} disabled={simBusy}><span className="scenario-icon hold-icon"><Clock3 size={16} /></span><span className="scenario-copy"><strong>Suspicious access pattern</strong><small>2 failed logins + recent SIM swap</small></span><DecisionBadge decision="HOLD" /><ArrowRight size={15} className="scenario-arrow" /></button>
              <button className="scenario-item" onClick={() => runPreset('decline')} disabled={simBusy}><span className="scenario-icon decline-icon"><ShieldAlert size={16} /></span><span className="scenario-copy"><strong>Account takeover attempt</strong><small>Recent SIM swap + new payee + ৳60,000</small></span><DecisionBadge decision="DECLINE" /><ArrowRight size={15} className="scenario-arrow" /></button>
            </div><div className="scenario-caveat"><CircleAlert size={14} /><span>Scenario buttons create a fresh backend session. Session state is in-memory and may be cleared when the API restarts.</span></div></div><div className="panel architecture-panel"><div className="panel-heading"><div><span className="eyebrow">SYSTEM ARCHITECTURE</span><h3>From event to decision</h3></div><span className="architecture-live"><span /> PROCESS FLOW</span></div><ArchitectureDiagram /><div className="architecture-foot"><span><i />STATEFUL SESSION</span><span><i />SEQUENTIAL EVENTS</span><span><i />RULE-MATCHED OUTPUT</span></div></div></div></section>

          <footer className="page-footer"><div className="footer-brand"><Shield size={15} /> NIGHT WATCH <span>·</span> RISK OPERATIONS</div><div className="footer-api"><Cloud size={14} />{API_BASE_URL}<span className="footer-divider">·</span><a href={`${API_BASE_URL}/docs`} target="_blank" rel="noreferrer">API docs <ExternalLink size={11} /></a></div><span className="footer-build">FRONTEND / DEMO CONSOLE</span></footer>
        </div>
      </main>
    </div>
  )
}